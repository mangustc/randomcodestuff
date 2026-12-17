import argparse
import multiprocessing as mp
import random
import time
from pathlib import Path
from PIL import Image, ImageDraw

MAP_PATH = Path(__file__).resolve().parent / "citymap.txt"
RUNS_PER_START = 40
MAX_STEPS = 5000
BOT_STRATEGY = (0.1, 1.0, 1.0, 1.0)
BOT_TTL_MIN = 15
BOT_TTL_MAX = 150
INIT_VEC = (-1, 0)
CELL_SIZE = 20
CELL_COLORS = {
    0: (235, 238, 242),
    1: (45, 52, 64),
    2: (180, 220, 255),
    3: (255, 224, 178),
    4: (76, 175, 80),
}
GRID_OUTLINE = (210, 215, 222)
BOT_COLOR = (220, 53, 69)
AGENT_COLOR = (25, 118, 210)


def parse_strategy(raw: str) -> tuple[float, float, float, float]:
    parts = [float(x.strip()) for x in raw.split(",")]
    if len(parts) != 4:
        raise ValueError("Strategy must have 4 comma-separated numbers")
    return parts[0], parts[1], parts[2], parts[3]


def load_map(path: Path):
    grid = [list(map(int, line.split())) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    h, w = len(grid), len(grid[0])
    starts = sorted((r, c) for r in range(h) for c in range(w) if grid[r][c] == 2)
    spawns = sorted((r, c) for r in range(h) for c in range(w) if grid[r][c] == 3)
    target = next((r, c) for r in range(h) for c in range(w) if grid[r][c] == 4)
    return grid, h, w, starts, spawns, target


def step_entity(grid, h, w, pos, vec, paused, strategy):
    r, c = pos
    dr, dc = vec
    p_back, w_left, w_straight, w_right = strategy

    def is_passable(nr, nc):
        return 0 <= nr < h and 0 <= nc < w and grid[nr][nc] != 1

    if paused:
        back = (-dr, -dc)
        nr, nc = r + back[0], c + back[1]
        if is_passable(nr, nc):
            return (nr, nc), back, False
        return pos, back, False

    left = (-dc, dr)
    straight = (dr, dc)
    right = (dc, -dr)
    back = (-dr, -dc)

    all_nbrs = [(d, (r + d[0], c + d[1])) for d in (left, straight, right, back) if is_passable(r + d[0], c + d[1])]
    if len(all_nbrs) == 1:
        d, npos = all_nbrs[0]
        return npos, d, False

    fwd = [
        (d, (r + d[0], c + d[1]), wt)
        for d, wt in ((left, w_left), (straight, w_straight), (right, w_right))
        if is_passable(r + d[0], c + d[1])
    ]
    if not fwd:
        nr, nc = r + back[0], c + back[1]
        return (nr, nc) if is_passable(nr, nc) else pos, back, False
    if len(fwd) == 1:
        d, npos, _ = fwd[0]
        return npos, d, False

    if random.random() < p_back:
        return pos, vec, True

    total_w = sum(wt for _, _, wt in fwd)
    if total_w <= 0:
        d, npos, _ = random.choice(fwd)
        return npos, d, False

    x = random.random() * total_w
    acc = 0.0
    for d, npos, wt in fwd:
        acc += wt
        if x <= acc:
            return npos, d, False
    d, npos, _ = fwd[-1]
    return npos, d, False


def worker_loop(conn, grid, h, w):
    random.seed()
    while True:
        msg = conn.recv()
        if msg is None:
            break
        pos, vec, paused, strategy = msg
        conn.send(step_entity(grid, h, w, pos, vec, paused, strategy))


def run_episode(start, spawns, target, bot_p, agent_strategy, agent_conn, acquire_bot_conn, free_bot_conns, record):
    agent_pos, agent_vec, agent_paused = start, INIT_VEC, False
    active_bots = []
    frames = [{"step": 0, "agent": list(start), "bots": []}] if record else None

    try:
        for step in range(1, MAX_STEPS + 1):
            occupied = {agent_pos}
            for b in active_bots:
                occupied.add(b[0])

            for sp in spawns:
                if sp not in occupied and random.random() < bot_p:
                    conn = acquire_bot_conn()
                    active_bots.append([sp, INIT_VEC, False, random.randint(BOT_TTL_MIN, BOT_TTL_MAX), conn])
                    occupied.add(sp)

            agent_conn.send((agent_pos, agent_vec, agent_paused, agent_strategy))
            for b in active_bots:
                b[4].send((b[0], b[1], b[2], BOT_STRATEGY))

            new_agent_pos, new_agent_vec, new_agent_paused = agent_conn.recv()
            new_bots = [b[4].recv() for b in active_bots]

            agent_dead = False
            dead_bots = set()

            for i, (b, (bn_pos, _, _)) in enumerate(zip(active_bots, new_bots)):
                if bn_pos == new_agent_pos or (bn_pos == agent_pos and new_agent_pos == b[0]):
                    agent_dead = True
                    dead_bots.add(i)

            n_bots = len(active_bots)
            for i in range(n_bots):
                ni_pos = new_bots[i][0]
                oi_pos = active_bots[i][0]
                for j in range(i + 1, n_bots):
                    nj_pos = new_bots[j][0]
                    oj_pos = active_bots[j][0]
                    if ni_pos == nj_pos or (ni_pos == oj_pos and nj_pos == oi_pos):
                        dead_bots.add(i)
                        dead_bots.add(j)

            agent_pos, agent_vec, agent_paused = new_agent_pos, new_agent_vec, new_agent_paused

            next_active_bots = []
            for i, (b, (bn_pos, bn_vec, bn_paused)) in enumerate(zip(active_bots, new_bots)):
                ttl = b[3] - 1
                if i in dead_bots or ttl <= 0:
                    free_bot_conns.append(b[4])
                else:
                    next_active_bots.append([bn_pos, bn_vec, bn_paused, ttl, b[4]])
            active_bots = next_active_bots

            if record:
                frames.append({
                    "step": step,
                    "agent": None if agent_dead else list(agent_pos),
                    "bots": [list(b[0]) for b in active_bots],
                })

            if agent_dead:
                return False, step, frames
            if agent_pos == target:
                return True, step, frames

        return False, MAX_STEPS, frames
    finally:
        for b in active_bots:
            free_bot_conns.append(b[4])


def save_frames_png(grid, h, w, frames, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("step_*.png"):
        f.unlink()

    base_img = Image.new("RGB", (w * CELL_SIZE, h * CELL_SIZE))
    base_draw = ImageDraw.Draw(base_img)
    for r in range(h):
        y0 = r * CELL_SIZE
        y1 = y0 + CELL_SIZE - 1
        for c in range(w):
            x0 = c * CELL_SIZE
            x1 = x0 + CELL_SIZE - 1
            val = grid[r][c]
            outline = None if val == 1 else GRID_OUTLINE
            base_draw.rectangle((x0, y0, x1, y1), fill=CELL_COLORS[val], outline=outline)

    for frame in frames:
        img = base_img.copy()
        draw = ImageDraw.Draw(img)
        for br, bc in frame["bots"]:
            x0, y0 = bc * CELL_SIZE + 3, br * CELL_SIZE + 3
            x1, y1 = (bc + 1) * CELL_SIZE - 4, (br + 1) * CELL_SIZE - 4
            draw.ellipse((x0, y0, x1, y1), fill=BOT_COLOR)

        if frame["agent"] is not None:
            ar, ac = frame["agent"]
            x0, y0 = ac * CELL_SIZE + 2, ar * CELL_SIZE + 2
            x1, y1 = (ac + 1) * CELL_SIZE - 3, (ar + 1) * CELL_SIZE - 3
            draw.ellipse((x0, y0, x1, y1), fill=AGENT_COLOR, outline=(255, 255, 255), width=2)

        img.save(out_dir / f"step_{frame['step']:04d}.png")


class SimulationPool:
    def __init__(self, grid, h, w, spawns, target):
        self.spawns = spawns
        self.target = target
        self.ctx = mp.get_context("fork")
        self.agent_conn, c_agent = self.ctx.Pipe()
        self.agent_proc = self.ctx.Process(target=worker_loop, args=(c_agent, grid, h, w))
        self.agent_proc.start()
        c_agent.close()
        self.bot_procs = []
        self.free_bot_conns = []
        self._grid_args = (grid, h, w)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    @property
    def peak_bot_processes(self) -> int:
        return len(self.bot_procs)

    def acquire_bot_conn(self):
        if self.free_bot_conns:
            return self.free_bot_conns.pop()
        p_conn, c_conn = self.ctx.Pipe()
        proc = self.ctx.Process(target=worker_loop, args=(c_conn, *self._grid_args))
        proc.start()
        c_conn.close()
        self.bot_procs.append(proc)
        return p_conn

    def run_episode(self, start, bot_p, agent_strategy, record=False):
        return run_episode(
            start,
            self.spawns,
            self.target,
            bot_p,
            agent_strategy,
            self.agent_conn,
            self.acquire_bot_conn,
            self.free_bot_conns,
            record,
        )

    def close(self):
        self.agent_conn.send(None)
        self.agent_conn.close()
        for conn in self.free_bot_conns:
            conn.send(None)
            conn.close()
        self.agent_proc.join()
        for proc in self.bot_procs:
            proc.join()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bot-p", type=float, default=0.01)
    parser.add_argument("--agent-strategy", type=str, default="0.1, 0.3, 0.3, 0.3")
    parser.add_argument("--save-steps", action="store_true", default=False)
    parser.add_argument("--save-steps-dir", type=str, default="./steps")
    args = parser.parse_args()

    agent_strategy = parse_strategy(args.agent_strategy)
    grid, h, w, starts, spawns, target = load_map(MAP_PATH)

    t0 = time.perf_counter()
    success_steps = []
    total_runs = len(starts) * RUNS_PER_START
    saved_episode = None
    captured_success = False

    with SimulationPool(grid, h, w, spawns, target) as pool:
        for start in starts:
            for _ in range(RUNS_PER_START):
                record = args.save_steps and not captured_success
                ok, steps, frames = pool.run_episode(start, args.bot_p, agent_strategy, record)
                if ok:
                    success_steps.append(steps)
                if record:
                    if ok:
                        saved_episode = (start, True, frames)
                        captured_success = True
                    elif saved_episode is None:
                        saved_episode = (start, False, frames)
        peak_bots = pool.peak_bot_processes

    elapsed = time.perf_counter() - t0

    if args.save_steps and saved_episode is not None:
        _, ok, frames = saved_episode
        save_frames_png(grid, h, w, frames, Path(args.save_steps_dir))
        print(f"saved={len(frames)} frames -> {args.save_steps_dir} (episode_success={ok})")

    n_ok = len(success_steps)
    avg_steps = f"{sum(success_steps) / n_ok:.2f}" if n_ok else "N/A"
    print(f"bot_p={args.bot_p}, agent_strategy={agent_strategy}")
    print(f"success={n_ok}/{total_runs} ({n_ok / total_runs * 100:.1f}%), avg_steps={avg_steps}")
    print(f"peak_bot_processes={peak_bots}, elapsed={elapsed:.2f}s")


if __name__ == "__main__":
    main()
