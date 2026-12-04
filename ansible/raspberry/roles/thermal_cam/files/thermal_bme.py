import struct
import time


STALE_SAMPLE_SEC = 15 * 60
ADC_SKIPPED = 0x80000

def _u16(data, offset):
    return struct.unpack_from("<H", bytes(data), offset)[0]


def _s16(data, offset):
    return struct.unpack_from("<h", bytes(data), offset)[0]


def _s12(value):
    return value - 4096 if value & 0x800 else value


class BME280SpiReader:
    """BME280 and BMP280 reader using the configured SPI bus and chip select."""

    def __init__(self, bus, device, speed_hz):
        import spidev

        self.spi = spidev.SpiDev()
        self.last_raw = None
        self.last_change = 0.0
        try:
            self.spi.open(bus, device)
            self.spi.max_speed_hz = speed_hz
            self.spi.mode = 0
            self._load_calibration()
            # Humidity oversampling must be configured before ctrl_meas.
            if self.model == "BME280":
                self._write(0xF2, 0x01)
            self._write(0xF5, 0xB0)  # Configure standby and filter while asleep.
            self._write(0xF4, 0x27)  # temperature/pressure x1, normal mode
            time.sleep(0.2)
        except Exception:
            self.spi.close()
            raise

    def close(self):
        self.spi.close()

    def _read(self, register, length):
        return self.spi.xfer2([register | 0x80] + [0] * length)[1:]

    def _write(self, register, value):
        self.spi.xfer2([register & 0x7F, value])

    def _load_calibration(self):
        chip_id = self._read(0xD0, 1)[0]
        if chip_id not in (0x58, 0x60):
            raise RuntimeError(f"Unexpected environmental sensor chip ID: 0x{chip_id:02X}")

        self.model = "BME280" if chip_id == 0x60 else "BMP280"
        self._write(0xE0, 0xB6)  # Soft reset the sensor only.
        time.sleep(0.01)
        deadline = time.monotonic() + 0.1
        while self._read(0xF3, 1)[0] & 1:  # Wait for calibration to copy from NVM.
            if time.monotonic() >= deadline:
                raise RuntimeError(f"{self.model} calibration reload timed out")
            time.sleep(0.005)
        cal1 = self._read(0x88, 26 if self.model == "BME280" else 24)
        self.t1, self.t2, self.t3 = _u16(cal1, 0), _s16(cal1, 2), _s16(cal1, 4)
        self.p1 = _u16(cal1, 6)
        self.p2, self.p3, self.p4 = _s16(cal1, 8), _s16(cal1, 10), _s16(cal1, 12)
        self.p5, self.p6, self.p7 = _s16(cal1, 14), _s16(cal1, 16), _s16(cal1, 18)
        self.p8, self.p9 = _s16(cal1, 20), _s16(cal1, 22)
        if self.model == "BMP280":
            return
        cal2 = self._read(0xE1, 7)
        self.h1 = cal1[25]
        self.h2, self.h3 = _s16(cal2, 0), cal2[2]
        self.h4 = _s12((cal2[3] << 4) | (cal2[4] & 0x0F))
        self.h5 = _s12((cal2[5] << 4) | (cal2[4] >> 4))
        self.h6 = cal2[6] - 256 if cal2[6] > 127 else cal2[6]

    def read(self):
        data = self._read(0xF7, 8 if self.model == "BME280" else 6)
        raw_pressure = (data[0] << 12) | (data[1] << 4) | (data[2] >> 4)
        raw_temperature = (data[3] << 12) | (data[4] << 4) | (data[5] >> 4)

        if ADC_SKIPPED in (raw_pressure, raw_temperature):
            raise RuntimeError(f"{self.model} returned a skipped measurement")
        now = time.monotonic()
        raw = (raw_pressure, raw_temperature)
        if raw != self.last_raw:
            self.last_raw = raw
            self.last_change = now
        elif now - self.last_change >= STALE_SAMPLE_SEC:
            raise RuntimeError(f"{self.model} raw readings unchanged for 15 minutes")

        var1 = (raw_temperature / 16384.0 - self.t1 / 1024.0) * self.t2
        var2 = ((raw_temperature / 131072.0 - self.t1 / 8192.0) ** 2) * self.t3
        t_fine = var1 + var2
        temperature = t_fine / 5120.0

        var1 = t_fine / 2.0 - 64000.0
        var2 = var1 * var1 * self.p6 / 32768.0
        var2 = var2 + var1 * self.p5 * 2.0
        var2 = var2 / 4.0 + self.p4 * 65536.0
        var1 = (self.p3 * var1 * var1 / 524288.0 + self.p2 * var1) / 524288.0
        var1 = (1.0 + var1 / 32768.0) * self.p1
        if var1 == 0:
            raise RuntimeError("Sensor pressure calibration is invalid")
        pressure = (1048576.0 - raw_pressure - var2 / 4096.0) * 6250.0 / var1
        var1 = self.p9 * pressure * pressure / 2147483648.0
        var2 = pressure * self.p8 / 32768.0
        pressure = (pressure + (var1 + var2 + self.p7) / 16.0) / 100.0

        humidity = None
        if self.model == "BME280":
            raw_humidity = (data[6] << 8) | data[7]
            humidity = t_fine - 76800.0
            humidity = (
                (raw_humidity - (self.h4 * 64.0 + self.h5 / 16384.0 * humidity))
                * (self.h2 / 65536.0 * (1.0 + self.h6 / 67108864.0 * humidity
                   * (1.0 + self.h3 / 67108864.0 * humidity)))
            )
            humidity *= 1.0 - self.h1 * humidity / 524288.0

        return {
            "available": True,
            "model": self.model,
            "temperature": round(temperature, 1),
            "humidity": round(max(0.0, min(100.0, humidity)), 1) if humidity is not None else None,
            "pressure": round(pressure, 1),
            "error": None,
        }
