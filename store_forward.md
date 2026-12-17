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

## MDRS: canyon T-Beams and mountain relays

Relaying is `device.role`. The mailbox flag is `store_forward.is_server`, and it does not make a node a relay.

Mountain nodes are `CLIENT` today (`configure-infra.py` never sets a role). A `CLIENT` already rebroadcasts. Moving one to `ROUTER` or `ROUTER_LATE` changes who is preferred and when it repeats a packet. It does not give the canyon radios a queue.

The canyon case this firmware can actually run:

- Two or more T-Beams walk out of sight of every mountain node. They keep hearing each other. Live position and text stay inside that group and are then dropped.
- A mountain node flickers into view. It receives whatever those T-Beams transmit during that window, and it rebroadcasts that live traffic. It does not receive the earlier canyon track.
- With store-and-forward on the mountain, a phone attached to a T-Beam can pull text the mountain already stored. That is downlink. The T-Beam still has nothing stored to push up.

### Mountain nodes

Use `ROUTER_LATE` on the summits. Several mountains that can hear each other should repeat after everyone else, so they cover a canyon glimpse without each one consuming a preferred hop. `installRoleDefaults(ROUTER_LATE)` marks the node unmessageable and sets the device-telemetry interval to one day. It leaves the infra position settings in place (`position_broadcast_secs` 86400, GPS update once a day, smart broadcast off).

Use `ROUTER` on a single primary summit only, the one that should win routing. Setting that role calls `installRoleDefaults(ROUTER)`, which also sets rebroadcast to `CORE_PORTNUMS_ONLY` (position, text, telemetry, and store-and-forward still pass) and resets intervals: position broadcast and device telemetry go to 12 hours, GPS update goes to one day. Re-apply the `configure-infra.py` position settings after the role change.

On every mountain node that should keep a text mailbox, and only those:

```
meshtastic --set device.role ROUTER_LATE
meshtastic --set store_forward.enabled true
meshtastic --set store_forward.is_server true
meshtastic --set store_forward.heartbeat true
```

`is_server` is what keeps the mailbox on if the role is still `CLIENT`. With `ROUTER` or `ROUTER_LATE`, `store_forward.enabled` alone is enough; set `is_server` anyway so a later role edit back to `CLIENT` does not turn the mailbox off. `heartbeat` lets a phone learn that this node is a server. The period is fixed at 900 seconds. It is not a config field.

The server only comes up on ESP32 or Portduino with at least 1 MB of free PSRAM. The hab T-Beam S3 Core boards qualify (`boards/tbeam-s3-core.json` sets `BOARD_HAS_PSRAM`; that file does not state the size). A board without PSRAM logs that store-and-forward is disabled and stays a normal relay.

Other ESP32-S3 targets in this firmware whose board file states at least 2 MB of PSRAM, which is enough for the 1 MB free check at startup:

8 MB:

- LILYGO T-Deck
- LILYGO T-Deck Pro, and the T-LoRa Pager build that uses the same board file
- Heltec V4 R8
- Elecrow Crowpanel (`ESP32-S3-WROOM-1-N16R8`)
- Hackaday Communicator
- Meshnology W10 (`ESP32-S3R8`, 8 MB OPI)
- the DIY ESP32-S3-DevKitC-1 clone targets

2 MB:

- Heltec V4
- LILYGO Mini ePaper S3
- Mesh-Tab (`ESP32-S3 WROOM-1 N16R2`)
- Waveshare ESP32-S3-Pico
- BPI-PicoW-S3
- ESP32-S3-FH4R2 (the `nibble-esp32` target)

A target that only sets `BOARD_HAS_PSRAM`, with no size in its board file, is not in this list. The boot check is free PSRAM, so a 2 MB board that has already used more than half of it still refuses to be a server. Leave `records` at 0 (about three quarters of free PSRAM), `history_return_max` at 25, and `history_return_window` at 240 minutes unless a summit is tight on RAM. History is served on the private channel 0. The module refuses the default channel.

Servers do not sync with each other. A T-Beam that glimpses one summit gets the text that summit heard, not a merged log from the other summits.

### Carried T-Beams

Leave these on `configure-astra.py`: role `CLIENT`, smart position at 1 m / 1 s, position broadcast every 60 s. Do not set `is_server`. Do not set `heartbeat`. A carried T-Beam S3 has PSRAM, so turning it into a server would make its companion treat it as the mailbox for the whole canyon trip.

`store_forward.enabled true` with `is_server false` makes the radio a client of the module. The firmware client records a heartbeat and does not request history by itself. The phone app sends `CLIENT_HISTORY` after it hears a mountain heartbeat. A headless T-Beam never pulls the mailbox.

### What a glimpse delivers

While the group is in the canyon, each T-Beam is "online" to the other because `NodeDB` counts any node heard in the last 2 hours. Position packets still go out, into that pair, and `sendOurPosition()` keeps only the newest one. When a summit comes into view, the next live packet can make it:

- Smart broadcast fires on the next 1 m of movement, so a few seconds of walking during the glimpse is enough to deliver the current fix.
- The 60 s timer delivers the current fix if they are stopped and the summit stays audible across that tick.
- A canned text sent while the summit is audible floods normally. The same text sent earlier reached the other T-Beam and was not kept for upload.

The base then has the latest fix that happened to be on the air during coverage. The path through the canyon is a gap.

A text replay is a poor match for a short glimpse. The phone has to hear a heartbeat first, and those are 15 minutes apart, so most glimpses never start a replay. When one does, the mountain sends at most 25 stored texts, one every 5 seconds (`packetTimeMax`), and only texts it received earlier. Pulling a full window takes about two minutes of continuous visibility, and the payload is downlink text, not the canyon coordinates.

### How to operate it

Treat the mesh as live-only for location. The map shows the last fix received at the hab, which updates when a T-Beam transmits while some mountain node can hear it. Plan on gaps for the whole time the party is in the canyon, including while the two radios can hear each other.

If a ridge comes into view and the hab needs that spot, keep walking or wait through one position period so a live packet goes out before the path drops again. Send any text that has to reach the hab during that same window.

Leave store-and-forward heartbeat and `is_server` on the mountains only. The carried radios stay clients so the pair in the canyon does not become its own mailbox.

A backlog of coordinates, flushed when a known summit is heard, is a firmware change. The log has to key off specific infrastructure node ids. The other T-Beam in the canyon must not count. Each stored sample has to go out later as a position packet carrying the original GPS timestamp (`position_flags` bit `TIMESTAMP`).
