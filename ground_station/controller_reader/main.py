import time
import struct
import pygame
import serial
import serial.tools.list_ports

try:
    import pygame._sdl2.controller as sdl2_controller
    HAS_SDL2_CONTROLLER = True
except ImportError:
    HAS_SDL2_CONTROLLER = False

START_BYTE = 0xAA

# Скорость передачи согласована с физической пропускной способностью LoRa
# (Ebyte 2.4 kbps, ~110-120мс Time-on-Air)
POLLING_INTERVAL = 0.120  # 120 мс (~8.3 Гц)

# Параметры адаптера
DEADZONE = 0.30       # 30% зона нечувствительности в центре
INVERT_Y = False      # Инверсия оси Y (при необходимости: True если вперед = отрицательное)

def find_serial_port() -> str:
    for p in serial.tools.list_ports.comports():
        dev = p.device.lower()
        if "usbserial" in dev or "ttyusb" in dev or "usbmodem" in dev:
            return p.device
    ports = list(serial.tools.list_ports.comports())
    if not ports:
        raise RuntimeError("Serial ports haven't been found!")
    return ports[0].device

def scale_stick(val: float, deadzone: float = DEADZONE, invert: bool = INVERT_Y) -> int:
    """Масштабирование координаты стика [-1.0 .. 1.0] -> 7 бит [0 .. 127] с deadzone"""
    if invert:
        val = -val
    if abs(val) <= deadzone:
        return 64
    val = max(-1.0, min(1.0, val))
    scaled = round((val + 1.0) * 0.5 * 127.0)
    return max(0, min(127, scaled))

def scale_trigger(val: float, starts_at_minus_one: bool = False) -> int:
    """Масштабирование курка -> 4 бита [0 .. 15]"""
    norm = (val + 1.0) * 0.5 if starts_at_minus_one else val
    norm = max(0.0, min(1.0, norm))
    scaled = round(norm * 15.0)
    return max(0, min(15, scaled))

def make_neutral_packet() -> bytes:
    """Генерация нейтрального пакета (стоп-кадр: стики по центру 64, курки 0, кнопки 0)"""
    return struct.pack("BBBBBBBB", START_BYTE, 64, 64, 64, 64, 0, 0, 0)

def send_failsafe_stop(ser: serial.Serial, count: int = 4):
    """Отправка аварийного стоп-пакета несколько раз для гарантированной остановки UGV"""
    stop_pkt = make_neutral_packet()
    for _ in range(count):
        try:
            ser.write(stop_pkt)
            ser.flush()
            time.sleep(0.02)
        except Exception as e:
            print(f"[FAILSAFE] Error sending stop packet: {e}")
            break
    print("[FAILSAFE] Neutral emergency stop sent to UGV.")


class UnifiedGamepad:
    """
    Универсальный адаптер геймпада с авто-определением:
    1. Приоритетно использует SDL2 GameController API (единый маппинг для DualSense, Xbox, Switch, Generic).
    2. При отсутствии маппинга переключается на профили classic pygame.joystick.
    """
    def __init__(self):
        self.mode = "NONE"
        self.controller = None
        self.joystick = None
        self.name = "Unknown"
        self.is_dualsense = False
        self.is_xbox = False

    def connect(self):
        pygame.event.pump()
        if HAS_SDL2_CONTROLLER and sdl2_controller.get_count() > 0:
            try:
                self.controller = sdl2_controller.Controller(0)
                self.controller.init()
                self.name = self.controller.name
                self.mode = "SDL2_CONTROLLER"
                print(f"[INFO] Connected via SDL2 GameController: {self.name}")
                return True
            except Exception as e:
                print(f"[WARN] SDL2 controller init failed ({e}), falling back to Joystick")

        if pygame.joystick.get_count() > 0:
            try:
                self.joystick = pygame.joystick.Joystick(0)
                self.joystick.init()
                self.name = self.joystick.get_name()
                self.mode = "CLASSIC_JOYSTICK"

                lower_name = self.name.lower()
                self.is_dualsense = any(k in lower_name for k in ("dualsense", "wireless controller", "ps5", "sony"))
                self.is_xbox = any(k in lower_name for k in ("xbox", "x-box", "microsoft"))

                profile_name = "DualSense" if self.is_dualsense else ("Xbox" if self.is_xbox else "Generic")
                print(f"[INFO] Connected via Pygame Joystick: {self.name} (Profile: {profile_name})")
                return True
            except pygame.error:
                return False

        return False

    def is_connected(self) -> bool:
        if self.mode == "SDL2_CONTROLLER" and self.controller:
            return self.controller.attached
        if self.mode == "CLASSIC_JOYSTICK" and self.joystick:
            return pygame.joystick.get_count() > 0
        return False

    def read_inputs(self):
        """
        Возвращает кортеж: (lx_7b, ly_7b, rx_7b, ry_7b, tl_4b, tr_4b, btn_mask)
        """
        if self.mode == "SDL2_CONTROLLER" and self.controller:
            # SDL2 контроллер отдает оси в диапазоне -32768..32767, курки 0..32767
            raw_lx = self.controller.get_axis(sdl2_controller.CONTROLLER_AXIS_LEFTX) / 32767.0
            raw_ly = self.controller.get_axis(sdl2_controller.CONTROLLER_AXIS_LEFTY) / 32767.0
            raw_rx = self.controller.get_axis(sdl2_controller.CONTROLLER_AXIS_RIGHTX) / 32767.0
            raw_ry = self.controller.get_axis(sdl2_controller.CONTROLLER_AXIS_RIGHTY) / 32767.0

            raw_lt = self.controller.get_axis(sdl2_controller.CONTROLLER_AXIS_TRIGGERLEFT) / 32767.0
            raw_rt = self.controller.get_axis(sdl2_controller.CONTROLLER_AXIS_TRIGGERRIGHT) / 32767.0

            btn_mask = 0
            if self.controller.get_button(sdl2_controller.CONTROLLER_BUTTON_LEFTSTICK):
                btn_mask |= (1 << 0)
            if self.controller.get_button(sdl2_controller.CONTROLLER_BUTTON_RIGHTSTICK):
                btn_mask |= (1 << 1)
            if self.controller.get_button(sdl2_controller.CONTROLLER_BUTTON_LEFTSHOULDER):
                btn_mask |= (1 << 2)
            if self.controller.get_button(sdl2_controller.CONTROLLER_BUTTON_RIGHTSHOULDER):
                btn_mask |= (1 << 3)

            lx = scale_stick(raw_lx)
            ly = scale_stick(raw_ly)
            rx = scale_stick(raw_rx)
            ry = scale_stick(raw_ry)
            tl = scale_trigger(raw_lt, starts_at_minus_one=False)
            tr = scale_trigger(raw_rt, starts_at_minus_one=False)

            return lx, ly, rx, ry, tl, tr, btn_mask

        elif self.mode == "CLASSIC_JOYSTICK" and self.joystick:
            # Адаптивный маппинг по профилям
            num_axes = self.joystick.get_numaxes()
            num_btns = self.joystick.get_numbuttons()

            raw_lx = self.joystick.get_axis(0) if num_axes > 0 else 0.0
            raw_ly = self.joystick.get_axis(1) if num_axes > 1 else 0.0

            if self.is_xbox:
                rx_idx, ry_idx = (3, 4) if num_axes > 4 else (2, 3)
                raw_rx = self.joystick.get_axis(rx_idx) if num_axes > rx_idx else 0.0
                raw_ry = self.joystick.get_axis(ry_idx) if num_axes > ry_idx else 0.0

                lt_idx = 2 if num_axes > 4 else 4
                rt_idx = 5 if num_axes > 5 else 5
                raw_lt = self.joystick.get_axis(lt_idx) if num_axes > lt_idx else 0.0
                raw_rt = self.joystick.get_axis(rt_idx) if num_axes > rt_idx else 0.0
                tl = scale_trigger(max(0.0, raw_lt), starts_at_minus_one=False)
                tr = scale_trigger(max(0.0, raw_rt), starts_at_minus_one=False)

                btn_mask = 0
                if num_btns > 8 and self.joystick.get_button(8): btn_mask |= (1 << 0)
                if num_btns > 9 and self.joystick.get_button(9): btn_mask |= (1 << 1)
                if num_btns > 4 and self.joystick.get_button(4): btn_mask |= (1 << 2)
                if num_btns > 5 and self.joystick.get_button(5): btn_mask |= (1 << 3)
            elif self.is_dualsense:
                raw_rx = self.joystick.get_axis(2) if num_axes > 2 else 0.0
                raw_ry = self.joystick.get_axis(3) if num_axes > 3 else 0.0

                raw_lt = self.joystick.get_axis(4) if num_axes > 4 else -1.0
                raw_rt = self.joystick.get_axis(5) if num_axes > 5 else -1.0
                tl = scale_trigger(raw_lt, starts_at_minus_one=True)
                tr = scale_trigger(raw_rt, starts_at_minus_one=True)

                btn_mask = 0
                if num_btns > 7 and self.joystick.get_button(7): btn_mask |= (1 << 0)
                if num_btns > 8 and self.joystick.get_button(8): btn_mask |= (1 << 1)
                if num_btns > 9 and self.joystick.get_button(9): btn_mask |= (1 << 2)
                if num_btns > 10 and self.joystick.get_button(10): btn_mask |= (1 << 3)
            else:
                raw_rx = self.joystick.get_axis(2) if num_axes > 2 else 0.0
                raw_ry = self.joystick.get_axis(3) if num_axes > 3 else 0.0
                raw_lt = self.joystick.get_axis(4) if num_axes > 4 else 0.0
                raw_rt = self.joystick.get_axis(5) if num_axes > 5 else 0.0
                tl = scale_trigger(max(0.0, raw_lt), starts_at_minus_one=False)
                tr = scale_trigger(max(0.0, raw_rt), starts_at_minus_one=False)

                btn_mask = 0
                for b in range(min(4, num_btns)):
                    if self.joystick.get_button(b):
                        btn_mask |= (1 << b)

            lx = scale_stick(raw_lx)
            ly = scale_stick(raw_ly)
            rx = scale_stick(raw_rx)
            ry = scale_stick(raw_ry)

            return lx, ly, rx, ry, tl, tr, btn_mask

        return 64, 64, 64, 64, 0, 0, 0


def wait_for_gamepad(pad: UnifiedGamepad) -> bool:
    print("[WAIT] Waiting for gamepad connection...")
    while True:
        pygame.event.pump()
        if pad.connect():
            return True
        time.sleep(0.5)


def main():
    pygame.init()
    if HAS_SDL2_CONTROLLER:
        sdl2_controller.init()
    pygame.joystick.init()

    pad = UnifiedGamepad()
    if not pad.connect():
        wait_for_gamepad(pad)

    port = find_serial_port()
    print(f"[SERIAL] Connecting to RS-485 bridge: {port}")
    ser = serial.Serial(port, 115200, timeout=1)
    time.sleep(2)

    cnt = 0
    print("[ACTIVE] Ground Station streaming to RS-485 link...")

    try:
        while True:
            t_start = time.perf_counter()

            # 1. Обработка системных событий Pygame
            for event in pygame.event.get():
                if event.type in (pygame.JOYDEVICEREMOVED,):
                    print("[WARNING] Gamepad disconnected!")
                    send_failsafe_stop(ser, count=4)
                    wait_for_gamepad(pad)

            # 2. Проверка состояния контроллера
            if not pad.is_connected():
                send_failsafe_stop(ser, count=4)
                wait_for_gamepad(pad)
                continue

            # 3. Чтение осей и кнопок через универсальный адаптер
            try:
                lx, ly, rx, ry, tl, tr, btn_mask = pad.read_inputs()
            except Exception as e:
                print(f"[ERROR] Reading gamepad inputs failed: {e}")
                send_failsafe_stop(ser, count=4)
                wait_for_gamepad(pad)
                continue

            # 4. Формирование 8-байтового фрейма RS-485
            packet = struct.pack(
                "BBBBBBBB",
                START_BYTE,
                lx, ly, rx, ry,
                tl, tr,
                btn_mask
            )

            ser.write(packet)
            ser.flush()

            if cnt % 20 == 0:
                print(
                    f"[{cnt:04d}] LX:{lx:3d} LY:{ly:3d} | RX:{rx:3d} RY:{ry:3d} | "
                    f"LT:{tl:2d} RT:{tr:2d} | BTN:0x{btn_mask:02X} | Mode:{pad.mode}"
                )
            cnt += 1

            dt = POLLING_INTERVAL - (time.perf_counter() - t_start)
            if dt > 0:
                time.sleep(dt)

    except KeyboardInterrupt:
        print("\n[STOP] Stopping Ground Station...")
        send_failsafe_stop(ser, count=4)
    finally:
        ser.close()
        pygame.quit()


if __name__ == "__main__":
    main()
