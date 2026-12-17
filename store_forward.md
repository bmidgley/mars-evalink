# Store and forward vs. delayed position tracks

Nothing in the current Meshtastic firmware, or in `mars-config/configure-astra.py`, saves a track of coordinates and uploads it later. Position packets go out live, and each node keeps only the latest fix.

Firmware reviewed: `../firmware`. Astra settings: `../mars-config/configure-astra.py`. Infra settings in `configure-infra.py` do not set store-and-forward either.

## What the radios do with coordinates

`PositionModule` broadcasts the current fix on two timers. Astra already sets both:

- Every `position.position_broadcast_secs` (60 s).
- Sooner, when smart broadcast is on, after moving at least `broadcast_smart_minimum_distance` (1 m) and waiting `broadcast_smart_minimum_interval_secs` (1 s).

Each send replaces the previous one. `sendOurPosition()` cancels the last position packet if it is still in the radio queue, and `NodeDB` stores a single position per node. There is no on-device track. A node that walks back into coverage sends wherever it is at that moment, within about a minute, or on the next 1 m of movement. The path from while it was out is gone.

Hearing another node does not gate this. "Online" (`NodeDB::getNumOnlineMeshNodes`) means any node heard in the last 2 hours, and that count only stretches the broadcast interval. The packet is still transmitted immediately to whoever is in radio range. Two nodes carried together keep exchanging live positions the whole time they are away from the rest of the mesh, and those packets are not kept for the base.

Broadcast position packets also clear `want_ack`, so there is no ack-based retry toward a distant node. `device.role` `TRACKER` raises the packet priority to `RELIABLE` and can sleep between sends. It still emits one live fix.

`position.time` on the packet is the clock at send time (`getValidTime`). The GPS solution time is included only when `position_flags` has `TIMESTAMP` (128). Astra uses 811 (`ALTITUDE | ALTITUDE_MSL | DOP | SATINVIEW | HEADING | SPEED`), which does not include that bit. Adding it (811 | 128 = 939) marks the one live packet with the GPS time of the current fix. It does not recover earlier points.

On a default (public) channel, firmware coerces `position_broadcast_secs` and `broadcast_smart_minimum_interval_secs` up to a role-aware minimum, with the smart interval floored at 5 minutes. Astra's private channel 0 PSK skips that floor, which is why 1 s / 1 m is honored.

## What Store and Forward configures

`store_forward` is a mailbox on a node that already heard the traffic. It is not a queue of the sender's own packets.

| Setting | Meaning |
|---|---|
| `store_forward.enabled` | Turn the module on |
| `store_forward.is_server` | This node stores and replays. Otherwise it is only a client |
| `store_forward.heartbeat` | Server broadcasts a heartbeat (default period 900 s) so a phone knows to ask |
| `store_forward.records` | How many packets to keep. 0 means about 3/4 of free PSRAM |
| `store_forward.history_return_max` | Max packets replayed per request (default 25) |
| `store_forward.history_return_window` | How far back a replay goes, in minutes (default 240) |

A server has to be an ESP32 or Portduino build with at least 1 MB of free PSRAM, and either `device.role` of `ROUTER` or `ROUTER_LATE`, or `is_server` set. The module refuses to serve history on the default channel.

`StoreForwardModule::wantPacket()` accepts only `TEXT_MESSAGE_APP` and `STORE_FORWARD_APP`. `historyAdd()` runs only for text the server has already received, so coordinates are never written into that buffer. Replay happens only when a client sends `CLIENT_HISTORY` (the phone app does this after a server heartbeat). The server then unicasts those stored texts back to the asker. A handheld that was out of range never delivered its packets to the server, so the server has nothing of that handheld to replay.

The client role does not run its own queue. `runOnce()` disables the thread unless the node is a server.

`StoreForwardPlusPlus` exists only as a protobuf (`STORE_FORWARD_PLUSPLUS_APP`). Nothing in `src/` implements it.

## Two nodes that go dark together

A client treats "the mesh is back" as "I heard a Store and Forward server heartbeat." If one of the carried nodes is `is_server` with `heartbeat` on, the other node's phone treats that companion as the router, pulls text history from it, and does not wait for infrastructure. The companion only has texts it overheard locally. It does not upload a backlog to the base, and the buffer still contains no positions.

If both carried nodes stay clients, they ignore each other for Store and Forward. They also still do not record a track. Live position broadcasts continue into that two-node bubble and then disappear.

"I hear nobody" cannot be the trigger for saving a track. Two nodes traveling together will always hear each other. A delayed track needs a firmware change: sample fixes into a local log, and later emit those samples as position packets that carry the original GPS timestamp. The trigger has to be "I have not heard a specific infrastructure node" (or a heartbeat from a server that is the base).
