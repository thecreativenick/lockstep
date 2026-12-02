# lockstep

A real-time strategy game for the browser with deterministic lockstep multiplayer, the
networking model classic RTS games use: only player commands go over the wire, every client
runs the same simulation tick by tick, and the states must stay bit-identical. Replays are
just the command log. The simulation is written twice, in Python (server checks and
headless clients) and in JavaScript (the browser client), and the two must agree bit for bit.

## Status

Early scaffold. Done so far:

- Q16.16 fixed-point math with saturation and floor rounding, integer square root and an
  overflow-free vector length. The sine table is computed with exact big-integer series, so
  it is identical on every machine.
- xorshift32 RNG with unbiased `below(n)`, part of the hashed state.
- The game state: units that move toward targets, ownership checks, spawn commands that use
  the shared RNG, and a per-tick state hash.
- A lockstep session: commands run `INPUT_DELAY` ticks after they are issued, a tick only
  runs when every player's batch for it is there, and peer hashes are compared to catch a
  desync on the exact tick it happens.

## Planned milestones

1. The real game rules: resources and workers, buildings and production queues, combat with
   attack range and cooldowns, fog of war.
2. Pathfinding on a tile map: A* with a flow field for group moves, and unit separation,
   all in fixed point.
3. The server: WebSocket relay with player slots, turn-batch forwarding, adaptive input delay
   from measured ping, and reconnect by replaying the command log.
4. Computer opponents (scripted build orders and attack waves, no machine learning), and a
   replay viewer with seeking via periodic snapshots.
5. The JavaScript port of the simulation for the canvas client, and a cross-check that runs
   both versions on the same command logs and compares hashes every tick.
6. Desync tooling: on a hash mismatch both clients dump their state, and a diff page shows
   the first field that differs.

## Success bar

Four clients (browser or headless) play 30-minute games against computer opponents over a
link with 150 ms latency and 5% jitter; 1,000 such headless games end with identical state
hashes on every client, and every replay reproduces its game's final hash.

## Development

```bash
pip install -e .[dev]
pytest
```
