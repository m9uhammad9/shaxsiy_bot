"""Rus piramidasi (bilyard): fizika, qoidalar va web-server.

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
MAX_SPEED = 2200.0
TZ = ZoneInfo("Asia/Tashkent")
PRICE = int(os.getenv("BILLIARD_PRICE", "40000"))  # 1 soat, so'm
MODES = {"2": 2, "3": 3, "4": 4, "j": 4}  # rejim: o'yinchilar soni ("j" = juft)
GOAL, LEAVE = 8, 5  # partiya / 3-4 kishilikda o'yindan chiqish
IDLE = 7 * 60  # shuncha vaqt hech kim o'ynamasa, stol yangilanadi
ABSENT = 30  # uzilgan o'yinchining navbati necha soniyadan keyin o'tadi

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
    """0 — qizil urish shari, 1..15 — oq sharlar uchburchakda."""
    balls = {0: [HEAD_X, H / 2]}
    n = 1
    for row in range(5):
        for k in range(row + 1):
            balls[n] = [FOOT_X + row * (R * math.sqrt(3) + .1), H / 2 + (k - row / 2) * (2 * R + .1)]
            n += 1
    return balls

def simulate(balls, angle, power, spin_x, spin_y):
    """Zarbani oxirigacha hisoblaydi. balls o'zgartiriladi.

    Har bir sharda tezlik (vx, vy) va aylanish tezligi (wx, wy) bor. Ular
    teng bo'lmasa shar sirpanadi: shundan "o'ttirma" va "orqaga qaytarish" chiqadi.
    """
    ids = sorted(balls)
    b = {i: [balls[i][0], balls[i][1], 0.0, 0.0, 0.0, 0.0] for i in ids}
    speed = MAX_SPEED * max(0.03, min(1.0, power) ** 1.4)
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

class Game:
    def __init__(self, breaker=0, mode="2"):
        self.mode, self.size = mode, MODES[mode]
        self.balls = rack()
        self.turn = self.breaker = breaker % self.size
        self.taken = [0] * self.size  # har kim tushirgan sharlar
        self.out = None  # 5 ta urib chiqib ketgan o'yinchi
        self.in_hand = False
        self.is_break = True
        self.winner = None  # o'rin raqami, juftlikda jamoa (0 yoki 1)
        self.message = "Birinchi zarba"

    def team(self, seat):
        return seat % 2 if self.mode == "j" else seat

    def total(self, team):
        return sum(n for i, n in enumerate(self.taken) if self.team(i) == team)

    def next_turn(self):
        self.turn = (self.turn + 1) % self.size
        if self.turn == self.out:
            self.turn = (self.turn + 1) % self.size

    def state(self):
        return {"balls": [self.balls.get(i) for i in range(16)], "turn": self.turn,
                "taken": self.taken, "out": self.out, "inHand": self.in_hand,
                "isBreak": self.is_break, "winner": self.winner, "message": self.message,
                "mode": self.mode}

    def can_place(self, x, y):
        return (R <= x <= W - R and R <= y <= H - R
                and all(math.hypot(x - p[0], y - p[1]) >= 2 * R for i, p in self.balls.items() if i))

    def shoot(self, angle, power, spin_x=0.0, spin_y=0.0, cue=None):
        if self.in_hand and cue and self.can_place(*cue):
            self.balls[0] = [float(cue[0]), float(cue[1])]
        me = self.turn
        res = simulate(self.balls, angle, power, spin_x, spin_y)
        potted, first = res["potted"], res["first"]

        foul = None
        if first is None:
            foul = "Hech bir sharga tegmadi"
        elif not res["rail"] and not potted:
            foul = "Hech bir shar bortga yetmadi"

        gained = 0 if foul else sum(1 for i in potted if i)
        if 0 in potted:
            left = [i for i in self.balls if i]
            if not foul and left:  # "svoy": qizil shar ham hisob, stoldan bitta oq olinadi
                del self.balls[random.choice(left)]
                gained += 1
            x = HEAD_X
            while not self.can_place(x, H / 2) and x > R + 3:
                x -= 3
            self.balls[0] = [x, H / 2]

        self.taken[me] += gained
        self.in_hand = bool(foul)
        self.is_break = False
        if self.total(self.team(me)) >= GOAL:
            self.winner = self.team(me)
            self.message = f"{GOAL} ta shar tushdi"
        elif not any(self.balls.keys() - {0}):  # oq shar qolmadi: kimda ko'p bo'lsa
            teams = {self.team(i) for i in range(self.size) if i != self.out}
            self.winner = max(teams, key=lambda t: (self.total(t), t == self.team(me)))
            self.message = "Sharlar tugadi, eng ko'p urgan yutdi"
        elif self.mode in ("3", "4") and self.out is None and self.taken[me] >= LEAVE:
            self.out = me
            self.next_turn()
            self.message = f"{LEAVE} ta urib, o'yindan chiqdi"
        elif gained:
            self.message = "Svoy! Yana uradi" if 0 in potted else "Shar tushdi, yana uradi"
        else:
            self.next_turn()
            self.message = foul or "Navbat almashdi"
        return res


def clear_path(balls, a, b, skip):
    """a dan b ga sharcha yo'li bo'shmi."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy) or 1
    for i, p in balls.items():
        if i in skip:
            continue
        k = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (length * length)))
        if math.hypot(p[0] - a[0] - dx * k, p[1] - a[1] - dy * k) < 2 * R:
            return False
    return True


def bot_shot(game):
    """Botning zarbasi: eng qulay shar va luzani tanlaydi, biroz xato qiladi."""
    balls, c = game.balls, game.balls[0]
    if game.is_break:
        return random.uniform(-.03, .03), random.uniform(.75, .9)
    best = None
    for i, b in balls.items():
        if not i:
            continue
        for px, py, _ in POCKETS:
            tx, ty = min(W - R, max(R, px)), min(H - R, max(R, py))
            to_pocket = math.hypot(tx - b[0], ty - b[1]) or 1
            ghost = (b[0] - (tx - b[0]) / to_pocket * 2 * R, b[1] - (ty - b[1]) / to_pocket * 2 * R)
            to_ghost = math.hypot(ghost[0] - c[0], ghost[1] - c[1]) or 1
            cut = ((ghost[0] - c[0]) * (tx - b[0]) + (ghost[1] - c[1]) * (ty - b[1])) / to_ghost / to_pocket
            if cut < .3 or not clear_path(balls, c, ghost, (0, i)) or not clear_path(balls, b, (tx, ty), (0, i)):
                continue
            value = cut / (1 + (to_ghost + to_pocket) / 600)
            if not best or value > best[0]:
                power = min(.85, .28 + (to_ghost + to_pocket / max(cut, .4)) / 2600)
                best = (value, math.atan2(ghost[1] - c[1], ghost[0] - c[0]), power)
    if best:
        return best[1] + random.gauss(0, .012), best[2]
    near = min((p for i, p in balls.items() if i), key=lambda p: math.hypot(p[0] - c[0], p[1] - c[1]))
    return math.atan2(near[1] - c[1], near[0] - c[0]) + random.gauss(0, .02), .55


class Room:
    def __init__(self):
        self.mode = "2"
        self.game = Game()
        self.seats = [None] * 4  # {"token", "name", "ws"}
        self.score = [0] * 4
        self.busy_until = 0.0
        self.started = None  # birinchi zarba vaqti
        self.bill = None
        self.matched = False  # hamma o'yinchi kelguncha mashq rejimi
        self.touched = time.time()
        self.skipper = None
        self.bots = None  # bot zarbalarini yurituvchi vazifa
        self.acted = time.time()  # oxirgi o'yin harakati

    @property
    def size(self):
        return MODES[self.mode]

    def online(self, seat):
        s = self.seats[seat]
        return bool(s and (s["ws"] is not None or s.get("bot")))

    def is_bot(self, seat):
        return bool(self.seats[seat] and self.seats[seat].get("bot"))

    def humans(self):
        return sum(1 for s in self.seats if s and s["ws"] is not None)

    def info(self):
        return {"players": [{"name": s["name"], "online": bool(s["ws"] is not None or s.get("bot")),
                             "bot": bool(s.get("bot"))} if s else None
                            for s in self.seats[:self.size]], "score": self.score[:self.size],
                "mode": self.mode, "price": PRICE, "bill": self.bill, "practice": not self.matched,
                "clock": {"start": clock_time(self.started), "elapsed": time.time() - self.started}
                         if self.started else None}

    def stop_clock(self, end=None):
        if not self.started:
            return False
        end = end or time.time()
        seconds = max(0, int(end - self.started))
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

    def start_match(self):
        """Hamma o'rin to'lgan bo'lsa o'yin boshlanadi."""
        if not self.matched and all(self.online(i) for i in range(self.size)):
            self.matched = True
            self.busy_until = 0.0
            self.game = Game(0, self.mode)  # mashqdan keyin sharlar qaytadan teriladi

    def set_mode(self, mode):
        if mode not in MODES or mode == self.mode:
            return False
        if any(self.online(i) and not self.is_bot(i) for i in range(MODES[mode], 4)):
            return False  # ortiqcha o'yinchi stoldan chiqishi kerak
        self.mode = mode
        for i in range(self.size, 4):
            self.seats[i] = None
        self.score = [0] * 4
        self.matched = False
        self.busy_until = 0.0
        self.game = Game(0, mode)
        self.start_match()
        return True

    def sit(self, token, name, ws):
        free = [i for i in range(self.size) if not self.online(i)]
        free = free or [i for i in range(self.size) if self.is_bot(i)]  # odam botning o'rnini oladi
        if not free:
            return None
        mine = [i for i in free if self.seats[i] and self.seats[i]["token"] == token]
        empty = [i for i in free if self.seats[i] is None]
        seat = (mine or empty or free)[0]
        self.seats[seat] = {"token": token if mine else secrets.token_hex(8), "name": name, "ws": ws}
        self.start_match()
        return seat

    def add_bot(self):
        free = [i for i in range(self.size) if not self.online(i)]
        if not free:
            return False
        n = 1 + sum(1 for i in range(4) if self.is_bot(i))
        self.seats[free[0]] = {"token": "", "name": f"Bot {n}", "ws": None, "bot": True}
        self.start_match()
        return True

    def reset(self, message):
        """Stol boshidan: o'yin, hisob va bo'sh o'rinlar tozalanadi."""
        for i, s in enumerate(self.seats):
            if s and (not self.humans() or (s["ws"] is None and not s.get("bot"))):
                self.seats[i] = None
        self.score = [0] * 4
        self.matched = False
        self.busy_until = 0.0
        self.game = Game(0, self.mode)
        self.start_match()
        self.game.message = message

    def expire(self, now):
        """Uzoq vaqt o'ynalmagan bo'lsa yangilaydi; vaqt hisobi oxirgi harakatda to'xtaydi."""
        if now - self.acted < IDLE or (self.game.is_break and not self.started):
            return False
        self.stop_clock(end=max(self.started or 0, self.acted))
        self.reset(f"{IDLE // 60} daqiqa o'ynalmadi, stol yangilandi")
        self.acted = now
        return True

    async def play(self, key, seat, args):
        """Bitta zarba: odamniki ham, botniki ham."""
        g = self.game
        practice = not self.matched
        if g.winner is not None or time.time() < self.busy_until:
            return
        if practice:
            g.turn = seat
        elif g.turn != seat or not any(self.online(i) for i in range(self.size) if i != seat):
            return
        self.busy_until = math.inf
        self.started = self.started or time.time()
        self.acted = time.time()
        out = g.out
        try:
            res = await asyncio.to_thread(g.shoot, *args)
        finally:
            self.busy_until = 0.0
        if self.game is not g:  # hisoblash paytida o'yin qaytadan boshlandi
            return
        self.busy_until = time.time() + len(res["frames"]) / 60 * .9
        if practice:
            g.turn, g.taken, g.out, g.message = seat, [0] * g.size, None, "Mashq"
            if g.winner is not None or len(g.balls) < 2:
                self.game = g = Game(seat, self.mode)
        elif g.winner is not None:
            for i in range(self.size):
                if g.team(i) == g.winner:
                    self.score[i] += 1
        elif g.out != out:
            g.message = f"{self.seats[g.out]['name']} {g.message}"
        await self.send({"type": "shot", "frames": res["frames"], "events": res["events"],
                         "state": g.state(), **self.info()})
        await tell_neighbor(key)
        self.watch_turn()
        self.watch_bots(key)

    def bot_turn(self):
        return (self.matched and self.game.winner is None and self.is_bot(self.game.turn)
                and self.humans() > 0)

    def watch_bots(self, key):
        if self.bot_turn() and (self.bots is None or self.bots.done()):
            self.bots = asyncio.create_task(self._bots(key))

    async def _bots(self, key):
        while self.bot_turn():
            game, seat = self.game, self.game.turn
            await asyncio.sleep(max(0.0, self.busy_until - time.time()) + 1.2)
            if self.game is not game or game.turn != seat or not self.bot_turn():
                continue
            angle, power = await asyncio.to_thread(bot_shot, game)
            await self.send({"type": "aim", "angle": angle, "power": power, "cue": None, "from": seat})
            await asyncio.sleep(1.8)
            if self.game is game and game.turn == seat and self.bot_turn():
                await self.play(key, seat, (angle, power))

    def watch_turn(self):
        """3-4 kishilikda navbatdagi o'yinchi uzilsa, o'yin to'xtab qolmaydi."""
        if self.size > 2 and self.matched and not self.online(self.game.turn) \
                and (self.skipper is None or self.skipper.done()):
            self.skipper = asyncio.create_task(self._skip_absent())

    async def _skip_absent(self):
        while self.size > 2 and self.matched and self.game.winner is None:
            game, turn = self.game, self.game.turn
            if self.online(turn):
                return
            await asyncio.sleep(ABSENT)
            if self.game is game and game.turn == turn and not self.online(turn) \
                    and any(self.online(i) for i in range(self.size)):
                game.next_turn()
                game.message = "Uzilgan o'yinchining navbati o'tdi"
                await self.send({"type": "new", "state": game.state(), **self.info()})
            elif not any(self.online(i) for i in range(self.size)):
                return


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
    if room:
        room.expire(time.time())
    seat = room.sit(request.query.get("token", ""), request.query.get("name", "")[:20] or "O'yinchi", ws) if room else None
    if seat is None:
        await ws.send_json({"type": "full"})
        await ws.close()
        return ws
    me = room.seats[seat]
    room.acted = time.time()
    await ws.send_json({"type": "hello", "seat": seat, "token": me["token"],
                        "state": room.game.state(), "other": summary(ROOMS.get(neighbor(key))), **room.info()})
    await room.send({"type": "room", **room.info()})
    if room.matched and room.game.is_break:
        await room.send({"type": "new", "state": room.game.state(), **room.info()}, skip=ws)
    await tell_neighbor(key)
    room.watch_bots(key)
    try:
        async for msg in ws:
            room.touched = time.time()
            if msg.type == WSMsgType.BINARY:  # ovoz (to'g'ridan-to'g'ri ulanish bo'lmasa)
                await room.send(bytes([seat]) + msg.data, skip=ws)
                continue
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                d = json.loads(msg.data)
                kind = d["type"]
                if kind in ("rtc", "aim", "face"):
                    if kind == "aim":
                        room.acted = time.time()
                    await room.send({**d, "from": seat}, skip=ws)
                elif kind == "shoot":
                    args = (num(d["angle"], -10, 10), num(d["power"], 0, 1),
                            num(d.get("sx", 0), -1, 1), num(d.get("sy", 0), -1, 1),
                            [num(v, 0, W) for v in d["cue"]] if d.get("cue") else None)
                    await room.play(key, seat, args)
                elif kind == "mode" and room.set_mode(d["mode"]):
                    room.acted = time.time()
                    await room.send({"type": "new", "state": room.game.state(), **room.info()})
                    await tell_neighbor(key)
                    room.watch_bots(key)
                elif kind == "bot" and room.add_bot():
                    room.acted = time.time()
                    await room.send({"type": "new", "state": room.game.state(), **room.info()})
                    await tell_neighbor(key)
                    room.watch_bots(key)
                elif kind == "leave":
                    # bittasi chiqsa o'yin ham, vaqt ham to'xtaydi
                    room.stop_clock()
                    await ws.send_json({"type": "left", **room.info()})
                    room.seats[seat] = None
                    me["ws"] = None
                    name = me["name"]
                    room.reset(f"{name} o'yindan chiqdi")
                    await room.send({"type": "new", "state": room.game.state(),
                                     "note": f"{name} chiqdi, o'yin to'xtadi", **room.info()})
                    break
                elif kind == "stop" and room.stop_clock():
                    await room.send({"type": "room", **room.info()})
                elif kind == "rematch" and room.game.winner is not None:
                    room.acted = time.time()
                    room.game = Game(room.game.breaker + 1, room.mode)
                    await room.send({"type": "new", "state": room.game.state(), **room.info()})
                    await tell_neighbor(key)
                    room.watch_turn()
                    room.watch_bots(key)
            except (KeyError, ValueError, TypeError):
                continue
    finally:
        if me["ws"] is ws:
            me["ws"] = None
        await room.send({"type": "room", **room.info()})
        room.watch_turn()
        await tell_neighbor(key)
    return ws

async def reap():
    while True:
        await asyncio.sleep(20)
        for key, room in list(ROOMS.items()):
            if room.expire(time.time()):
                await room.send({"type": "new", "state": room.game.state(), "note": room.game.message, **room.info()})
                await tell_neighbor(key)

async def index(request):
    return web.FileResponse(Path(__file__).with_name("billiard.html"), headers={"Cache-Control": "no-cache"})

async def three(request):
    return web.FileResponse(Path(__file__).with_name("three.module.min.js"),
                            headers={"Content-Type": "text/javascript", "Cache-Control": "max-age=86400"})

async def background(app):
    task = asyncio.create_task(reap())
    yield
    task.cancel()

async def start_web():
    app = web.Application()
    app.cleanup_ctx.append(background)
    app.add_routes([web.get("/", index), web.get("/ws", socket), web.get("/three.js", three)])
    app.router.add_static("/assets/", Path(__file__).with_name("assets"))
    runner = web.AppRunner(app, access_log=None)  # xona kodi logga tushmasin
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080"))).start()
    return runner

async def main():
    await start_web()
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())
