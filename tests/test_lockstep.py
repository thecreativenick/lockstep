import math
import random

import pytest

from lockstep import INPUT_DELAY, Command, Desync, GameState, LockstepSession
from lockstep import fixed as F


# fixed point

def test_basic_arithmetic_is_exact():
    assert F.mul(F.from_ratio(3, 2), F.from_int(4)) == F.from_int(6)
    assert F.div(F.from_int(1), F.from_int(3)) == 21845  # floor(65536 / 3)
    assert F.div(F.from_int(-1), F.from_int(3)) == -21846  # rounds toward -inf
    assert F.mul(F.from_int(40000), F.from_int(40000)) == F.MAX  # saturates
    with pytest.raises(ZeroDivisionError):
        F.div(F.ONE, 0)


@pytest.mark.parametrize("n", [0, 1, 2, 3, 4, 100, 12345, 2**15 - 1])
def test_sqrt_is_floor_of_true_root(n):
    r = F.sqrt(F.from_int(n))
    exact = math.isqrt(n << 32)
    assert r == exact


def test_length_does_not_overflow():
    dx, dy = F.from_int(300), F.from_int(400)
    assert F.mul(dx, dx) == F.MAX  # the naive way saturates...
    assert F.length(dx, dy) == F.from_int(500)  # ...length() does not


def test_sine_table_matches_correctly_rounded_values():
    assert len(F.SINE_TABLE) == 1025
    for i, v in enumerate(F.SINE_TABLE):
        assert v == round(math.sin(math.pi / 2 * i / 1024) * 65536), i


def test_sin_cos_symmetry():
    for a in range(0, 4096, 7):
        assert F.sin(a) == -F.sin(-a)
        assert F.cos(a) == F.sin(a + 1024)
        s, c = F.sin(a), F.cos(a)
        assert abs(F.mul(s, s) + F.mul(c, c) - F.ONE) <= 4


def test_rng_sequence_is_fixed_and_unbiased_helper():
    r = F.Rng(1)
    # xorshift32 from seed 1: known first outputs.
    assert [r.next_u32() for _ in range(3)] == [270369, 67634689, 2647435461]
    r = F.Rng(42)
    counts = [0] * 6
    for _ in range(6000):
        counts[r.below(6)] += 1
    assert all(900 < c < 1100 for c in counts)


# simulation

def P(x, y):
    return F.from_int(x), F.from_int(y)


def test_unit_walks_to_target_and_stops():
    g = GameState(seed=1)
    u = g.spawn(owner=0, x=0, y=0, speed=F.ONE)
    g.step([Command(0, 0, "move", (u.id,), *P(3, 4))])
    for _ in range(4):
        g.step([])
    assert u.target is not None
    g.step([])
    assert (u.x, u.y) == P(3, 4) and u.target is None


def test_foreign_units_cannot_be_commanded():
    g = GameState(seed=1)
    u = g.spawn(owner=1, x=0, y=0)
    g.step([Command(0, 0, "move", (u.id,), *P(5, 5))])
    assert u.target is None


def test_command_order_inside_a_tick_does_not_matter():
    cmds = [Command(p, 0, "spawn", (), *P(p, p)) for p in range(4)]
    a, b = GameState(seed=9), GameState(seed=9)
    a.step(cmds)
    b.step(list(reversed(cmds)))
    assert a.hash() == b.hash()


def random_game(seed, n_ticks=200, players=3, tamper_at=None):
    """Two sessions get the same commands (in different arrival orders); returns both."""
    rng = random.Random(seed)
    sessions = [LockstepSession(seed, list(range(players))) for _ in range(2)]
    for tick in range(n_ticks):
        for p in range(players):
            cmds = []
            if rng.random() < 0.3:
                cmds.append(Command(p, tick, "spawn", (), *P(rng.randrange(50), rng.randrange(50))))
            if rng.random() < 0.5:
                ids = tuple(sorted(rng.sample(range(1, 30), 3)))
                cmds.append(Command(p, tick, "move", ids, *P(rng.randrange(100), rng.randrange(100))))
            exec_tick = tick + INPUT_DELAY
            for i, s in enumerate(sessions):
                batch = list(reversed(cmds)) if i else cmds
                if tamper_at == tick and i == 1 and p == 0:
                    batch = batch + [Command(p, tick, "spawn", (), *P(1, 1))]  # client 1 only
                s.receive(p, exec_tick, batch)
        for s in sessions:
            assert s.advance()
        sessions[0].check_peer_hash(sessions[1].state.tick, sessions[1].hashes[tick + 1], peer=1)
    return sessions


@pytest.mark.parametrize("seed", range(5))
def test_two_clients_stay_in_sync(seed):
    a, b = random_game(seed)
    assert a.state.hash() == b.state.hash()
    assert len(a.state.units) > 10


def test_tampered_command_is_caught_on_the_tick_it_runs():
    with pytest.raises(Desync) as exc:
        random_game(3, tamper_at=50)
    assert exc.value.tick == 50 + INPUT_DELAY + 1


def test_session_waits_for_every_player():
    s = LockstepSession(seed=1, players=[0, 1])
    assert s.local_batch(0, []) == INPUT_DELAY  # issued at tick 0, runs at tick 3
    for _ in range(INPUT_DELAY):
        assert s.advance()  # the first ticks need no commands
    assert not s.ready() and not s.advance()  # player 1's batch for tick 3 is missing
    s.receive(1, INPUT_DELAY, [])
    assert s.advance()
    assert s.state.tick == INPUT_DELAY + 1
    s.receive(1, 9, [])
    with pytest.raises(ValueError):
        s.receive(1, 9, [])
