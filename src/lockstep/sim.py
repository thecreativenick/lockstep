"""The deterministic game simulation and the lockstep command schedule.

Every client runs this same simulation. Only player commands travel over the network; each
command is scheduled to run INPUT_DELAY ticks after it was issued, which hides network
latency. After each tick every client hashes its state; a hash that differs between clients
is a desync, and the tick it first happened on is what you debug.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass, field

from . import fixed as F

TICK_RATE = 20  # simulation ticks per second
INPUT_DELAY = 3  # ticks between issuing a command and running it


@dataclass
class Unit:
    id: int
    owner: int
    x: int  # fixed-point world position
    y: int
    hp: int
    speed: int  # fixed-point distance per tick
    target: tuple[int, int] | None = None


@dataclass(frozen=True)
class Command:
    player: int
    issued_tick: int
    kind: str  # "move", "stop", "spawn"
    unit_ids: tuple[int, ...] = ()
    x: int = 0
    y: int = 0


@dataclass
class GameState:
    seed: int
    tick: int = 0
    units: dict[int, Unit] = field(default_factory=dict)
    next_id: int = 1

    def __post_init__(self):
        self.rng = F.Rng(self.seed)

    def spawn(self, owner: int, x: int, y: int, hp: int = 100,
              speed: int = F.from_ratio(1, 2)) -> Unit:
        u = Unit(self.next_id, owner, x, y, hp, speed)
        self.units[u.id] = u
        self.next_id += 1
        return u

    def apply(self, cmd: Command) -> None:
        if cmd.kind == "spawn":
            # Spread spawns a little with the shared RNG, to show that it stays in sync.
            jitter_x = F.from_int(self.rng.below(5) - 2)
            jitter_y = F.from_int(self.rng.below(5) - 2)
            self.spawn(cmd.player, cmd.x + jitter_x, cmd.y + jitter_y)
            return
        for uid in cmd.unit_ids:
            u = self.units.get(uid)
            if u is None or u.owner != cmd.player:
                continue  # commands for dead or foreign units are ignored on every client
            u.target = (cmd.x, cmd.y) if cmd.kind == "move" else None

    def step(self, commands: list[Command]) -> None:
        # A fixed order (player, then issue tick, then content) so that every client
        # applies same-tick commands identically, whatever order they arrived in.
        for cmd in sorted(commands, key=_command_key):
            self.apply(cmd)
        for uid in sorted(self.units):
            u = self.units[uid]
            if u.target is None:
                continue
            dx, dy = u.target[0] - u.x, u.target[1] - u.y
            dist = F.length(dx, dy)
            if dist <= u.speed:
                u.x, u.y = u.target
                u.target = None
            else:
                # Exact integer scaling; floor division rounds the same way everywhere.
                u.x += dx * u.speed // dist
                u.y += dy * u.speed // dist
        self.tick += 1

    def hash(self) -> str:
        """A digest of every field that affects the future of the game."""
        h = hashlib.blake2b(digest_size=8)
        h.update(struct.pack("<qqI", self.tick, self.next_id, self.rng.state))
        for uid in sorted(self.units):
            u = self.units[uid]
            tx, ty = u.target if u.target is not None else (0, 0)
            h.update(struct.pack("<qqqqqq?qq", u.id, u.owner, u.x, u.y, u.hp, u.speed,
                                 u.target is not None, tx, ty))
        return h.hexdigest()


def _command_key(c: Command):
    return (c.player, c.issued_tick, c.kind, c.unit_ids, c.x, c.y)


class Desync(Exception):
    def __init__(self, tick: int, hashes: dict[int, str]):
        super().__init__(f"desync at tick {tick}: {hashes}")
        self.tick = tick
        self.hashes = hashes


class LockstepSession:
    """One client's view: its own simulation, plus the commands every player has sent.

    The simulation may only advance to tick T once it has the command batch of every player
    for T (an empty batch still has to arrive). That is what keeps clients in step.
    """

    def __init__(self, seed: int, players: list[int]):
        self.state = GameState(seed)
        self.players = sorted(players)
        # tick -> player -> commands (None until that player's batch for the tick arrives)
        self.batches: dict[int, dict[int, list[Command]]] = {}
        self.hashes: dict[int, str] = {}  # our state hash after each tick
        for t in range(INPUT_DELAY):  # the first ticks have no commands by definition
            self.batches[t] = {p: [] for p in self.players}

    def local_batch(self, player: int, commands: list[Command]) -> int:
        """Commands issued now run at current tick + INPUT_DELAY; returns that tick."""
        exec_tick = self.state.tick + INPUT_DELAY
        self.receive(player, exec_tick, commands)
        return exec_tick

    def receive(self, player: int, exec_tick: int, commands: list[Command]) -> None:
        slot = self.batches.setdefault(exec_tick, {})
        if player in slot:
            raise ValueError(f"player {player} sent two batches for tick {exec_tick}")
        slot[player] = list(commands)

    def ready(self) -> bool:
        slot = self.batches.get(self.state.tick, {})
        return all(p in slot for p in self.players)

    def advance(self) -> bool:
        """Run one tick if every batch for it is here. Returns False if still waiting."""
        if not self.ready():
            return False
        slot = self.batches.pop(self.state.tick)
        self.state.step([c for p in self.players for c in slot[p]])
        self.hashes[self.state.tick] = self.state.hash()
        return True

    def check_peer_hash(self, tick: int, peer_hash: str, peer: int) -> None:
        mine = self.hashes.get(tick)
        if mine is not None and mine != peer_hash:
            raise Desync(tick, {-1: mine, peer: peer_hash})
