"""Rohde & Schwarz CMW500 Wideband Radio Communication Tester driver."""

import asyncio
import time
from app.instruments.registry import register
from app.instruments.drivers.callbox.base import BaseCallBox, SensitivityResult


@register("cmw500")
class CMW500(BaseCallBox):
    """Driver for CMW500 call box."""

    async def set_technology(self, tech: str) -> None:
        if tech == "LTE":
            await self.scpi_write("CONFigure:LTE:SIGN:STATe ON")
            await self.scpi_write("CONFigure:NR:SIGN:STATe OFF")
        elif tech == "NR":
            await self.scpi_write("CONFigure:LTE:SIGN:STATe OFF")
            await self.scpi_write("CONFigure:NR:SIGN:STATe ON")

    async def set_band(self, band: str, dl_channel: int, ul_channel: int) -> None:
        await self.scpi_write(f"CONFigure:LTE:SIGN:CHANnel:DL {dl_channel}")
        await self.scpi_write(f"CONFigure:LTE:SIGN:CHANnel:UL {ul_channel}")

    async def set_cell_power(self, power_dbm: float) -> None:
        await self.scpi_write(f"CONFigure:LTE:SIGN:DL:POWer {power_dbm:.1f}")

    async def wait_for_connection(self, timeout: float = 10.0) -> bool:
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            state = await self.scpi_query("FETCh:LTE:SIGN:STATe?")
            if "ATT" in state:
                return True
            await asyncio.sleep(0.5)
        return False

    async def measure_sensitivity(
        self,
        target_bler: float = 0.05,
        start_power: float = -80.0,
        stop_power: float = -110.0,
        step: float = 1.0,
        measurements_per_step: int = 200,
        debounce_repeat_count: int = 3,
        progress_callback=None,
        on_point_recorded=None,
        before_step=None,
    ) -> SensitivityResult:
        sweep_data = []
        t0 = time.monotonic()
        last_bler = 1.0

        power = start_power
        while power >= stop_power:
            if before_step:
                await before_step()
            await self.set_cell_power(power)
            await asyncio.sleep(0.1)
            bler_str = await self.scpi_query(f"FETCh:LTE:SIGN:BLER? {measurements_per_step}")
            try:
                bler = float(bler_str)
            except ValueError:
                bler = 1.0

            sweep_data.append({"power_dbm": round(power, 1), "bler": bler, "subframes": measurements_per_step})

            if on_point_recorded:
                on_point_recorded(sweep_data[-1])

            if progress_callback:
                progress_callback(power, bler)

            last_bler = bler
            # 跨越 5% 目标后停止，不再往下探
            if len(sweep_data) >= 2:
                prev = sweep_data[-2]["bler"]
                if prev <= target_bler < bler:
                    break
            if len(sweep_data) == 1 and bler > target_bler:
                break

            power -= step

        # 在「末个达标」与「首个超标」之间插值
        fail_idx = next(
            (i for i, pt in enumerate(sweep_data) if pt["bler"] > target_bler),
            None,
        )
        if fail_idx is None:
            sensitivity = sweep_data[-1]["power_dbm"] if sweep_data else stop_power
        elif fail_idx == 0:
            sensitivity = sweep_data[0]["power_dbm"]
        else:
            p_good = sweep_data[fail_idx - 1]
            p_fail = sweep_data[fail_idx]
            denom = p_fail["bler"] - p_good["bler"]
            if abs(denom) < 1e-12:
                sensitivity = p_good["power_dbm"]
            else:
                ratio = (target_bler - p_good["bler"]) / denom
                sensitivity = p_good["power_dbm"] + ratio * (
                    p_fail["power_dbm"] - p_good["power_dbm"]
                )

        elapsed = time.monotonic() - t0
        return SensitivityResult(
            sensitivity_dbm=round(sensitivity, 2),
            target_bler=target_bler,
            achieved_bler=last_bler,
            sweep_data=sweep_data,
            measurement_time_s=elapsed,
        )
