/* Arduino binding for the BHMS-Compact C library (bhms.h).
 *
 * Maps the HAL onto the Arduino core: a Stream (usually Serial), EEPROM for the
 * persistent boot epoch, millis() and an optional stop pin. The wrapper header is
 * not named BHMS.h because that would collide with bhms.h on case-insensitive
 * filesystems.
 *
 * Example (see examples/LedAnalog):
 *   BHMSDevice bhms(Serial, dev);
 *   void setup() { Serial.begin(115200); bhms.begin(); }
 *   void loop()  { bhms.poll(); }
 *
 * Stop pin: the asserting edge is latched in an interrupt (on interrupt-capable
 * pins) and reported to the endpoint on its next poll, so short pulses are not lost.
 * Long handlers still delay the endpoint's reaction (see sdk/c/README.md).
 *
 * Thread-safety: call begin() and poll() from the main loop only.
 */
#ifndef BHMS_DEVICE_H
#define BHMS_DEVICE_H

#include <Arduino.h>
#include <EEPROM.h>

#include "bhms.h"
#include "bhms_epoch.h"

#if defined(ESP32) || defined(ESP8266)
#  if defined(IRAM_ATTR)
#    define BHMS_ISR_ATTR IRAM_ATTR
#  elif defined(ICACHE_RAM_ATTR)
#    define BHMS_ISR_ATTR ICACHE_RAM_ATTR
#  else
#    define BHMS_ISR_ATTR
#  endif
#else
#  define BHMS_ISR_ATTR
#endif

class BHMSDevice {
public:
    /* port: byte stream to the gateway. dev: the capability table (static).
     * stop_pin: digital input that is the hardware stop, or -1 for none; it is
     * asserted at LOW when stop_active_low (INPUT_PULLUP is configured by begin()).
     * eeprom_addr: first EEPROM byte, or -1 for volatile sessions.
     * epoch_slots: zero preserves the original 4-byte counter. Reserve at least two
     * erased 16-byte slots explicitly for a wear-leveled, CRC-checked counter. */
    BHMSDevice(Stream &port, const bhms_device &dev, int8_t stop_pin = -1,
               bool stop_active_low = true, int eeprom_addr = 0, uint8_t node_id = 0, uint8_t epoch_slots = 0)
        : port_(port), dev_(dev), stop_pin_(stop_pin), stop_low_(stop_active_low),
          eeprom_addr_(eeprom_addr), node_id_(node_id), epoch_slots_(epoch_slots), hold_cb_(0) {}

    void setNodeId(uint8_t node_id) {
        if (node_id == BHMS_NODE_BROADCAST) return;
        node_id_ = node_id;
        bhms_set_node_id(&ep_, node_id);
    }
    void onHold(bhms_hold_fn cb) { hold_cb_ = cb; bhms_set_hold_handler(&ep_, cb); }

    /* Persist the next boot epoch and arm the endpoint. Returns BHMS_OK or an
     * error if the capability table does not fit the configured bounds. */
    bhms_err begin() {
        ep_.dev = 0;  // poll() stays inert if the EEPROM range check fails
        if (node_id_ == BHMS_NODE_BROADCAST) return BHMS_ERR_INVALID;
        if (eeprom_addr_ >= 0) {
            uint32_t bytes = epoch_slots_ ? (uint32_t)epoch_slots_ * BHMS_EPOCH_SLOT_BYTES : sizeof(uint32_t);
            uint32_t end = (uint32_t)eeprom_addr_ + bytes;
            if (epoch_slots_ == 1 || end < (uint32_t)eeprom_addr_)
                return BHMS_ERR_INVALID;
#if defined(ARDUINO_ARCH_RP2040) || defined(ESP32) || defined(ESP8266)
            if ((uint32_t)EEPROM.length() < end) {
                uint32_t init_len = end < 256u ? 256u : end;
#  if defined(ESP32)
                if (!EEPROM.begin((size_t)init_len)) return BHMS_ERR_INVALID;
#  else
                EEPROM.begin((size_t)init_len);
#  endif
            }
#endif
            if (end > (uint32_t)EEPROM.length())
                return BHMS_ERR_INVALID;
        }
        hal_.ctx = this;
        hal_.uart_read = &BHMSDevice::uartRead;
        hal_.uart_write = &BHMSDevice::uartWrite;
        hal_.millis = &BHMSDevice::now;
        hal_.stop_pin = stop_pin_ >= 0 ? &BHMSDevice::stopPin : 0;
        hal_.epoch_load = eeprom_addr_ >= 0 ? &BHMSDevice::epochLoad : 0;
        hal_.epoch_store = eeprom_addr_ >= 0 ? &BHMSDevice::epochStore : 0;
        if (stop_pin_ >= 0) {
            pinMode(stop_pin_, stop_low_ ? INPUT_PULLUP : INPUT);
            /* Latch the asserting edge in an ISR: a stop pulse shorter than one pass
             * of loop() (or a long handler) must still stop the device. Pins without
             * an interrupt (digitalPinToInterrupt == NOT_AN_INTERRUPT) are level-polled. */
            if (digitalPinToInterrupt(stop_pin_) != NOT_AN_INTERRUPT)
                attachInterrupt(digitalPinToInterrupt(stop_pin_), &BHMSDevice::stopIsr,
                                stop_low_ ? FALLING : RISING);
        }
        bhms_err err = bhms_init(&ep_, &dev_, &hal_);
        if (err == BHMS_OK) {
            if (node_id_ != 0) bhms_set_node_id(&ep_, node_id_);
            if (hold_cb_ != 0) bhms_set_hold_handler(&ep_, hold_cb_);
        }
        return err;
    }

    /* Service the link; call every loop() iteration. */
    void poll() { bhms_poll(&ep_); }

    /* The underlying endpoint, for bhms_op_finish / bhms_publish / bhms_stop_confirmed. */
    bhms_endpoint &endpoint() { return ep_; }

private:
    static BHMSDevice &self(void *ctx) { return *static_cast<BHMSDevice *>(ctx); }
    static int uartRead(void *ctx) { return self(ctx).port_.read(); }
    static void uartWrite(void *ctx, const uint8_t *buf, size_t n) { self(ctx).port_.write(buf, n); }
    static uint32_t now(void *) { return millis(); }
    static BHMS_ISR_ATTR volatile uint8_t &latch() {
        static volatile uint8_t v; /* set by the ISR, consumed by stopPin() */
        return v;
    }
    static BHMS_ISR_ATTR void stopIsr() { latch() = 1; }
    static int stopPin(void *ctx) {
        BHMSDevice &d = self(ctx);
        uint8_t latched;
        noInterrupts();
        latched = latch();
        latch() = 0;
        interrupts();
        return latched || ((digitalRead(d.stop_pin_) == LOW) == d.stop_low_);
    }
    static int readSlot(void *ctx, uint16_t slot, uint8_t *out) {
        int addr = self(ctx).eeprom_addr_ + slot * BHMS_EPOCH_SLOT_BYTES;
        for (uint8_t i = 0; i < BHMS_EPOCH_SLOT_BYTES; ++i) out[i] = EEPROM.read(addr + i);
        return 0;
    }
    static int commit() {
#if defined(ARDUINO_ARCH_RP2040) || defined(ESP32) || defined(ESP8266)
        if (!EEPROM.commit()) return -1;
#endif
        return 0;
    }
    static int writeSlot(void *ctx, uint16_t slot, const uint8_t *in) {
        int addr = self(ctx).eeprom_addr_ + slot * BHMS_EPOCH_SLOT_BYTES;
        for (uint8_t i = 0; i < BHMS_EPOCH_SLOT_BYTES; ++i) EEPROM.put(addr + i, in[i]);
        return commit();
    }
    static int epochLoad(void *ctx, uint32_t *epoch) {
        BHMSDevice &d = self(ctx);
        if (!d.epoch_slots_) {
            EEPROM.get(d.eeprom_addr_, *epoch);
            return 0;
        }
        bhms_epoch_hal hal = {ctx, d.epoch_slots_, readSlot, writeSlot, 0};
        bhms_epoch_ring ring;
        if (bhms_epoch_ring_init(&ring, &hal) != 0 || ring.degraded) return -1;
        *epoch = bhms_epoch_ring_load(&ring);
        return 0;
    }
    static int epochStore(void *ctx, uint32_t epoch) {
        BHMSDevice &d = self(ctx);
        if (d.epoch_slots_) {
            bhms_epoch_hal hal = {ctx, d.epoch_slots_, readSlot, writeSlot, 0};
            bhms_epoch_ring ring;
            if (bhms_epoch_ring_init(&ring, &hal) != 0) return -1;
            return bhms_epoch_ring_store(&ring, epoch);
        }
        int addr = d.eeprom_addr_;
        uint32_t back = 0;
        EEPROM.put(addr, epoch);
        if (commit() != 0) return -1;
        EEPROM.get(addr, back);
        return back == epoch ? 0 : -1;
    }

    Stream &port_;
    const bhms_device &dev_;
    int8_t stop_pin_;
    bool stop_low_;
    int eeprom_addr_;
    uint8_t node_id_;
    uint8_t epoch_slots_;
    bhms_hold_fn hold_cb_;
    bhms_hal hal_;
    bhms_endpoint ep_;
};

#endif
