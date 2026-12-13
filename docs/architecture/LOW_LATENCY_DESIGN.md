# HW-2 Low-Latency Design

---

## 1. Latency Architecture & Design Budgets

In astronaut health monitoring, latency requirements differ sharply by path: **local anomaly detection and SOS acknowledgement feedback must be sub-second and deterministic**, whereas **AI research synthesis** is interactive (`~1–5 s`) and strictly off the critical path.

| Path # | Stage Transition | Target Engineering Budget | Architectural Mechanism |
|---|---|---|---|
| **L1** | Sensor FIFO → Validated 1 Hz Sample | `< 25 ms` (processing per tick) | Hardware I²C-A @ 100 kHz; burst FIFO reads; O(1) IIR & ring-buffer DSP |
| **L2** | Validated Sample → Watch TFT Display | `< 50 ms` | Core-1 FreeRTOS queue → dirty-rectangle SPI @ 40 MHz (no full-screen clear) |
| **L3** | Watch 1 Hz Frame → Mission Control UI | `< 150 ms` (LAN) | Persistent MQTT TCP + zero-wait WebSocket fan-out *before* batch DB commit |
| **L4** | Threshold/Baseline Breach → Local Alert | `< 2 ms` compute after persistence window | Lock-free pure C++17 state machine (`hw2_core::AlertEngine`) on ESP32 |
| **L5** | SOS Countdown Complete → Dashboard Banner | `< 150 ms` (when online) | High-priority GPIO ISR → `SOSTask` (Prio 5) → immediate MQTT publish + WS broadcast |
| **L6** | Typed Question → Assistant Response | `< 50 ms` (sensor data) / `< 4 s` (RAG+LLM) | Regex intent router bypasses LLM for sensor facts; GPU Q4 model (`qwen2.5`) + embedded Qdrant |
| **L7** | Voice PTT Release → Spoken Audio Start | `< 5 s` (local GPU/CPU) | Chunked 16 kHz mono PCM upload + `faster-whisper` (`int8`/`fp16`) + `Piper` ONNX TTS |

> [!IMPORTANT]
> The figures above are **design budgets**, not claimed measurements. Actual measured latencies (and bench measurement procedures for hardware-only stages) are recorded in [LATENCY_TESTING.md](file:///c:/Users/moham/Desktop/starforge/docs/testing/LATENCY_TESTING.md).

---

## 2. ESP32 Firmware Real-Time Optimizations

1. **Dual-Core FreeRTOS Task Pinning & Priority Discipline:**
   * **Core 1 (Deterministic Real-Time Core):** Runs `SOSTask` (priority 5, highest), `SensorTask` (priority 4), and `UITask` (priority 3). Wi-Fi/TCP stack interrupts and blocking TLS/socket handshakes execute on **Core 0**, preventing network jitter from stalling 100 Hz PPG FIFO draining or touch responsiveness.
   * **Zero Blocking `delay()` Loops:** Tasks synchronize on `vTaskDelayUntil` (periodic sampling), `xTaskNotifyFromISR` (SOS button & touch IRQ), and bounded FreeRTOS queues (`xQueueSend` / `xQueueReceive`).
2. **100 kHz Dual-Bus I²C Burst Transfers:**
   * `MAX30102` unread samples are read in multi-byte burst transactions (`6 bytes × N samples`) from register `0x07` rather than single-byte polling.
   * The `MPU6050`-compatible accelerometer and gyroscope registers (`0x3B`–`0x48`, 14 bytes) are fetched in a single burst transaction (`~1.3 ms` at 100 kHz); this conservative rate reduces timeouts on the current jumper-wire harness.
3. **Dirty-Rectangle SPI Display Rendering:**
   * Clearing and redrawing a full `320×240×16-bit` frame (`153.6 KB`) at 40 MHz takes `~31 ms` plus command overhead and causes visible flicker. `UITask` tracks per-tile dirty flags and redraws only changed numeric regions and status badges (`< 5 ms` typical per 1 Hz update).
4. **Static Allocation & Bounded Serialization:**
   * `hw2_core` uses fixed-size circular buffers (`std::array`) with zero dynamic heap allocation inside the 100 Hz / 50 Hz inner loops, preventing heap fragmentation over multi-day missions.

---

## 3. Base Station Ingestion & Database Optimizations

1. **Broadcast-Before-Commit Telemetry Fan-Out:**
   * Upon envelope validation and deduplication, `vitals.live` frames are pushed to in-memory WebSocket subscriber queues immediately, while historical `sensor_readings` inserts can flush in micro-batches without adding disk fsync latency to live Mission Control charts.
   * Safety-critical state transitions (`sos.event`, `alert.event`) bypass batch buffers and commit synchronously.
2. **Time-Series Indexing:**
   * `sensor_readings` defines composite B-tree indexes on `(astronaut_id, ts_utc DESC)` and a unique index on `(device_id, ts_utc)` (plus BRIN index recommendations on PostgreSQL for multi-week missions), keeping `1h`/`6h`/`24h`/`7d` bucketed aggregations sub-50 ms.

---

## 4. AI, Vector Search & Audio Latency Optimizations

1. **Zero-LLM Fast Path for Personal Telemetry Queries:**
   * Questions such as *"What is my current heart rate?"*, *"Do I have any pending reminders?"*, or *"Explain why my temperature reading is unreliable"* are resolved directly by the deterministic intent router against `AssistantDataProvider` in milliseconds—eliminating LLM cold-start and token-generation delay while guaranteeing zero numeric hallucination.
2. **Warm Local LLM & Quantized Weights:**
   * Ollama runs quantized models (`qwen2.5:1.5b` / `qwen2.5:3b` Q4_K_M, fitting comfortably inside the base workstation's 6 GB RTX 4050 VRAM) with `keep_alive` enabled and bounded `num_ctx` (`2048`–`4096`) and `num_predict` (`≤ 180` tokens for watch channel).
3. **In-Process Vector Retrieval:**
   * Embedded/local Qdrant searches HNSW / cosine vectors over pre-chunked aerospace biomedical notes in single-digit milliseconds with zero external API round-trip.
4. **Compact Watch Audio Format (`u8_16k`):**
   * Downlink speech to the watch is served as `16 kHz`, 8-bit unsigned mono WAV (`16 KB/s`), halving Wi-Fi transfer time compared to 16-bit PCM and matching the 8-bit `312.5 kHz` LEDC PWM output stage directly without floating-point decoding on the ESP32.
