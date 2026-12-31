"""8 sharli bilyard: fizika, qoidalar va web-server.

Hamma zarba serverda hisoblanadi, ikkala o'yinchi bir xil kadrlarni ko'radi.
"""
import asyncio, json, math, os, random, secrets, time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from aiohttp import web, WSMsgType

# o'lchamlar: 1000 birlik = 2.54 m stol
W, H, R = 1000.0, 500.0, 11.25
G = 3862.0
MU_SLIDE, MU_ROLL = 0.2, 0.016
E_BALL, E_RAIL = 0.95, 0.78
MAX_SPEED = 3200.0
TZ = ZoneInfo("Asia/Tashkent")
PRICE = int(os.getenv("BILLIARD_PRICE", "40000"))  # 1 soat, so'm

def clock_time(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M")

def cost(seconds):
    return round(PRICE * seconds / 3600 / 100) * 100  # 100 so'mgacha yaxlitlanadi
HEAD_X, FOOT_X = W * 0.25, W * 0.75

POCKETS = [(-7, -7, 24), (W / 2, -15, 20), (W + 7, -7, 24),
           (-7, H + 7, 24), (W / 2, H + 15, 20), (W + 7, H + 7, 24)]

def _cushions():
    c, m, j = 30.0, 21.0, 18.0  # burchak og'zi, o'rta og'iz, jag' chuqurligi
    segs = []
    for y, out in ((0.0, -1), (H, 1)):
        for x1, x2, d1, d2 in ((c, W / 2 - m, -j, j * .35), (W / 2 + m, W - c, -j * .35, j)):
            segs += [(x1, y, x2, y), (x1, y, x1 + d1, y + out * j), (x2, y, x2 + d2, y + out * j)]
    for x, out in ((0.0, -1), (W, 1)):
        segs += [(x, c, x, H - c), (x, c, x + out * j, c - j), (x, H - c, x + out * j, H - c + j)]
    return segs

CUSHIONS = _cushions()

def rack():
    balls = {0: [HEAD_X, H / 2]}
    solids, stripes = list(range(1, 8)), list(range(9, 16))
    random.shuffle(solids)
    random.shuffle(stripes)
    # uchburchak: o'rtada 8, pastki burchaklarda har xil guruh
    corner_a, corner_b = solids.pop(), stripes.pop()
    rest = solids + stripes
    random.shuffle(rest)
    order = []
    for i in range(15):
        order.append(8 if i == 4 else corner_a if i == 10 else corner_b if i == 14 else rest.pop())
    i = 0
    for row in range(5):
        for k in range(row + 1):
            balls[order[i]] = [FOOT_X + row * (R * math.sqrt(3) + .1), H / 2 + (k - row / 2) * (2 * R + .1)]
            i += 1
    return balls

def simulate(balls, angle, power, spin_x, spin_y):
    """Zarbani oxirigacha hisoblaydi. balls o'zgartiriladi.

    Har bir sharda tezlik (vx, vy) va aylanish tezligi (wx, wy) bor. Ular
    teng bo'lmasa shar sirpanadi: shundan "o'ttirma" va "orqaga qaytarish" chiqadi.
    """
    ids = sorted(balls)
    b = {i: [balls[i][0], balls[i][1], 0.0, 0.0, 0.0, 0.0] for i in ids}
    speed = MAX_SPEED * max(0.03, min(1.0, power))
    cue = b[0]
    cue[2], cue[3] = math.cos(angle) * speed, math.sin(angle) * speed
    cue[4], cue[5] = cue[2] * spin_y * 1.1, cue[3] * spin_y * 1.1
    side = spin_x * speed * 0.35

    frames, events = [], []
    potted, first_hit, rail_after_hit = [], None, False
    t, next_frame = 0.0, 0.0

    def snapshot():
        frames.append([[round(b[i][0], 1), round(b[i][1], 1)] if i in b else None for i in range(16)])

    def event(kind, strength):
        if strength > 25:
            events.append([round(t, 3), kind, round(min(1.0, strength / 1800), 2)])

    events.append([0, "cue", round(max(.1, power), 2)])
    while t < 30:
        if t >= next_frame:
            snapshot()
            next_frame += 1 / 60
        vmax = max((math.hypot(s[2], s[3]) for s in b.values()), default=0)
        wmax = max((math.hypot(s[4], s[5]) for s in b.values()), default=0)
        if vmax < 3 and wmax < 3:
            break
        dt = min(1 / 240, 4.0 / max(vmax, 1))
        t += dt
        for s in b.values():
            ux, uy = s[2] - s[4], s[3] - s[5]
            u = math.hypot(ux, uy)
            if u > 3.5 * MU_SLIDE * G * dt:  # sirpanish
                k = MU_SLIDE * G * dt / u
                s[2] -= ux * k
                s[3] -= uy * k
                s[4] += ux * k * 2.5
                s[5] += uy * k * 2.5
            else:  # dumalash
                vx, vy = (5 * s[2] + 2 * s[4]) / 7, (5 * s[3] + 2 * s[5]) / 7
                v = math.hypot(vx, vy)
                k = max(0.0, v - MU_ROLL * G * dt) / v if v else 0.0
                s[2] = s[4] = vx * k
                s[3] = s[5] = vy * k
            s[0] += s[2] * dt
            s[1] += s[3] * dt

        live = list(b)
        for n, i in enumerate(live):
            p = b[i]
            for j in live[n + 1:]:
                o = b[j]
                dx, dy = o[0] - p[0], o[1] - p[1]
                if abs(dx) >= 2 * R or abs(dy) >= 2 * R:
                    continue
                d = math.hypot(dx, dy)
                if d >= 2 * R or d == 0:
                    continue
                nx, ny = dx / d, dy / d
                push = (2 * R - d) / 2
                p[0] -= nx * push
                p[1] -= ny * push
                o[0] += nx * push
                o[1] += ny * push
                rel = (p[2] - o[2]) * nx + (p[3] - o[3]) * ny
                if rel <= 0:
                    continue
                imp = rel * (1 + E_BALL) / 2
                p[2] -= imp * nx
                p[3] -= imp * ny
                o[2] += imp * nx
                o[3] += imp * ny
                if i == 0 and first_hit is None:
                    first_hit = j
                event("ball", rel)

        for i in list(b):
            s = b[i]
            if R < s[0] < W - R and R < s[1] < H - R:
                continue
            for x1, y1, x2, y2 in CUSHIONS:
                ex, ey = x2 - x1, y2 - y1
                k = max(0.0, min(1.0, ((s[0] - x1) * ex + (s[1] - y1) * ey) / (ex * ex + ey * ey)))
                dx, dy = s[0] - (x1 + ex * k), s[1] - (y1 + ey * k)
                d = math.hypot(dx, dy)
                if d >= R or d == 0:
                    continue
                nx, ny = dx / d, dy / d
                s[0] += nx * (R - d)
                s[1] += ny * (R - d)
                vn = s[2] * nx + s[3] * ny
                if vn >= 0:
                    continue
                s[2] -= (1 + E_RAIL) * vn * nx
                s[3] -= (1 + E_RAIL) * vn * ny
                s[4] *= .6
                s[5] *= .6
                if i == 0 and side:  # yon aylanish bortda burchakni o'zgartiradi
                    s[2] += -ny * side
                    s[3] += nx * side
                    side *= .45
                if first_hit is not None:
                    rail_after_hit = True
                event("rail", -vn)
            gone = any(math.hypot(s[0] - px, s[1] - py) < pr for px, py, pr in POCKETS)
            if gone or not (-30 < s[0] < W + 30 and -30 < s[1] < H + 30):
                potted.append(i)
                event("pocket", 900)
                del b[i]

    snapshot()
    balls.clear()
    balls.update({i: [s[0], s[1]] for i, s in b.items()})
    return {"frames": frames, "events": events, "potted": potted,
            "first": first_hit, "rail": rail_after_hit}

def group_of(n):
    return "solid" if 1 <= n <= 7 else "stripe" if n >= 9 else "eight"

class Game:
    def __init__(self, breaker=0):
        self.balls = rack()
        self.turn = self.breaker = breaker
        self.groups = [None, None]
        self.in_hand = False
        self.is_break = True
        self.winner = None
        self.message = "Birinchi zarba"

    def state(self):
        return {"balls": [self.balls.get(i) for i in range(16)], "turn": self.turn,
                "groups": self.groups, "inHand": self.in_hand, "isBreak": self.is_break,
                "winner": self.winner, "message": self.message}

    def can_place(self, x, y):
        return (R <= x <= W - R and R <= y <= H - R
                and all(math.hypot(x - p[0], y - p[1]) >= 2 * R for i, p in self.balls.items() if i))

    def shoot(self, angle, power, spin_x=0.0, spin_y=0.0, cue=None):
        if self.in_hand and cue and self.can_place(*cue):
            self.balls[0] = [float(cue[0]), float(cue[1])]
        me, other = self.turn, 1 - self.turn
        mine = self.groups[me]
        cleared = mine is not None and not any(group_of(i) == mine for i in self.balls if i)
        res = simulate(self.balls, angle, power, spin_x, spin_y)
        potted, first = res["potted"], res["first"]

        foul = None
        if 0 in potted:
            foul = "Oq shar lunkaga tushdi"
        elif first is None:
            foul = "Hech qaysi sharga tegmadi"
        elif mine is None and first == 8 and not self.is_break:
            foul = "Avval 8 ga urib bo'lmaydi"
        elif mine and group_of(first) != ("eight" if cleared else mine):
            foul = "Birinchi noto'g'ri sharga tegdi"
        elif not potted and not res["rail"]:
            foul = "Hech bir shar bortga yetmadi"

        if 8 in potted:
            if self.is_break:
                x = FOOT_X
                while not self.can_place(x, H / 2) and x < W - R - 3:
                    x += 3
                self.balls[8] = [x, H / 2]
                potted.remove(8)
            else:
                self.winner = me if cleared and not foul else other
                self.message = "8 toza tushdi" if self.winner == me else "8 noto'g'ri tushdi"

        if 0 in potted:
            x = HEAD_X
            while not self.can_place(x, H / 2) and x > R + 3:
                x -= 3
            self.balls[0] = [x, H / 2]

        if self.winner is None:
            objects = [i for i in potted if i not in (0, 8)]
            if mine is None and objects and not foul and not self.is_break:
                g = group_of(objects[0])
                self.groups[me] = g
                self.groups[other] = "stripe" if g == "solid" else "solid"
            g = self.groups[me]
            keep = not foul and any(g is None or group_of(i) == g for i in objects)
            if not keep:
                self.turn = other
            self.in_hand = bool(foul)
            self.message = foul or ("Yana sizning navbatingiz" if keep else "Navbat almashdi")
        self.is_break = False
        return res


class Room:
    def __init__(self):
        self.game = Game()
        self.seats = [None, None]  # {"token", "name", "ws"}
        self.score = [0, 0]
        self.busy_until = 0.0
        self.started = None  # birinchi zarba vaqti
        self.bill = None
        self.matched = False  # ikkinchi o'yinchi kelguncha mashq rejimi
        self.touched = time.time()

    def info(self):
        return {"players": [{"name": s["name"], "online": s["ws"] is not None} if s else None
                            for s in self.seats], "score": self.score,
                "price": PRICE, "bill": self.bill, "practice": not self.matched,
                "clock": {"start": clock_time(self.started), "elapsed": time.time() - self.started}
                         if self.started else None}

    def stop_clock(self):
        if not self.started:
            return False
        end = time.time()
        seconds = int(end - self.started)
        self.bill = {"id": secrets.token_hex(4), "start": clock_time(self.started), "end": clock_time(end),
                     "seconds": seconds, "price": PRICE, "total": cost(seconds)}
        self.started = None
        return True

    async def send(self, msg, skip=None):
        for s in self.seats:
            if s and s["ws"] is not None and s["ws"] is not skip:
                try:
                    await (s["ws"].send_bytes(msg) if isinstance(msg, bytes) else s["ws"].send_json(msg))
                except (ConnectionError, RuntimeError):
                    pass

    def sit(self, token, name, ws):
        free = [i for i, s in enumerate(self.seats) if s is None or s["ws"] is None]
        if not free:
            return None
        mine = [i for i in free if self.seats[i] and self.seats[i]["token"] == token]
        empty = [i for i in free if self.seats[i] is None]
        seat = (mine or empty or free)[0]
        self.seats[seat] = {"token": token if mine else secrets.token_hex(8), "name": name, "ws": ws}
        if not self.matched and all(s and s["ws"] is not None for s in self.seats):
            self.matched = True
            self.busy_until = 0.0
            self.game = Game()  # mashqdan keyin sharlar qaytadan teriladi
        return seat


ROOMS: dict[str, Room] = {}

def get_room(code):
    now = time.time()
    for k, r in list(ROOMS.items()):
        if now - r.touched > 6 * 3600 and not any(s and s["ws"] is not None for s in r.seats):
            del ROOMS[k]
    if code not in ROOMS:
        if len(ROOMS) >= 50:
            return None
        ROOMS[code] = Room()
    return ROOMS[code]

def neighbor(key):
    return key[:-1] + ("2" if key[-1] == "1" else "1")

def summary(room):
    if not room:
        return {"balls": None, "online": 0}
    return {"balls": room.game.state()["balls"],
            "online": sum(1 for s in room.seats if s and s["ws"] is not None)}

async def tell_neighbor(key):
    """Qo'shni stoldagilar bu stolni ham ko'rib turadi."""
    other = ROOMS.get(neighbor(key))
    if other:
        await other.send({"type": "other", **summary(ROOMS.get(key))})

def new_code():
    return secrets.token_urlsafe(9)

def num(v, lo, hi):
    v = float(v)
    if not math.isfinite(v):
        raise ValueError(v)
    return max(lo, min(hi, v))

async def socket(request):
    code = request.query.get("room", "")
    if not (6 <= len(code) <= 32):
        raise web.HTTPBadRequest()
    key = code + (":2" if request.query.get("stol") == "2" else ":1")
    ws = web.WebSocketResponse(heartbeat=25, max_msg_size=64 * 1024)
    await ws.prepare(request)
    room = get_room(key)
    seat = room.sit(request.query.get("token", ""), request.query.get("name", "")[:20] or "O'yinchi", ws) if room else None
    if seat is None:
        await ws.send_json({"type": "full"})
        await ws.close()
        return ws
    me = room.seats[seat]
    await ws.send_json({"type": "hello", "seat": seat, "token": me["token"],
                        "state": room.game.state(), "other": summary(ROOMS.get(neighbor(key))), **room.info()})
    await room.send({"type": "room", **room.info()})
    if room.matched and room.game.is_break:
        await room.send({"type": "new", "state": room.game.state(), **room.info()}, skip=ws)
    await tell_neighbor(key)
    try:
        async for msg in ws:
            room.touched = time.time()
            other = room.seats[1 - seat]
            if msg.type == WSMsgType.BINARY:  # ovoz (to'g'ridan-to'g'ri ulanish bo'lmasa)
                await room.send(msg.data, skip=ws)
                continue
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                d = json.loads(msg.data)
                kind = d["type"]
                if kind in ("rtc", "aim", "face"):
                    await room.send({**d, "from": seat}, skip=ws)
                elif kind == "shoot":
                    g = room.game
                    practice = not room.matched
                    if g.winner is not None or time.time() < room.busy_until:
                        continue
                    if practice:
                        g.turn = seat
                    elif g.turn != seat or not other or other["ws"] is None:
                        continue
                    args = (num(d["angle"], -10, 10), num(d["power"], 0, 1),
                            num(d.get("sx", 0), -1, 1), num(d.get("sy", 0), -1, 1),
                            [num(v, 0, W) for v in d["cue"]] if d.get("cue") else None)
                    room.busy_until = math.inf
                    room.started = room.started or time.time()
                    try:
                        res = await asyncio.to_thread(g.shoot, *args)
                    finally:
                        room.busy_until = 0.0
                    room.busy_until = time.time() + len(res["frames"]) / 60 * .9
                    if practice:
                        if room.game is not g:  # hisoblash paytida do'st keldi
                            continue
                        g.turn, g.groups, g.message = seat, [None, None], "Mashq"
                        if g.winner is not None:
                            room.game = g = Game(seat)
                    elif g.winner is not None:
                        room.score[g.winner] += 1
                    await room.send({"type": "shot", "frames": res["frames"], "events": res["events"],
                                     "state": g.state(), **room.info()})
                    await tell_neighbor(key)
                elif kind == "stop" and room.stop_clock():
                    await room.send({"type": "room", **room.info()})
                elif kind == "rematch" and room.game.winner is not None:
                    room.game = Game(1 - room.game.breaker)
                    await room.send({"type": "new", "state": room.game.state(), **room.info()})
                    await tell_neighbor(key)
            except (KeyError, ValueError, TypeError):
                continue
    finally:
        if me["ws"] is ws:
            me["ws"] = None
        await room.send({"type": "room", **room.info()})
        await tell_neighbor(key)
    return ws

async def index(request):
    return web.FileResponse(Path(__file__).with_name("billiard.html"), headers={"Cache-Control": "no-cache"})

async def three(request):
    return web.FileResponse(Path(__file__).with_name("three.module.min.js"),
                            headers={"Content-Type": "text/javascript", "Cache-Control": "max-age=86400"})

async def start_web():
    app = web.Application()
    app.add_routes([web.get("/", index), web.get("/ws", socket), web.get("/three.js", three)])
    runner = web.AppRunner(app, access_log=None)  # xona kodi logga tushmasin
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080"))).start()
    return runner

async def main():
    await start_web()
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())
