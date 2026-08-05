"""Anritsu MT8821C callbox driver (Raw Socket SCPI)."""

import asyncio
import logging
import re
import time

from app.instruments.registry import register
from app.instruments.drivers.callbox.base import BaseCallBox, SensitivityResult
from app.instruments.setup import InstrumentSetup
from app.test_engine.search import SearchConfig, SearchEngine

logger = logging.getLogger(__name__)


@register("mt8821c")
class MT8821C(BaseCallBox):
    """MT8821C driver — 使用安立 Call Processing 原生命令集。"""

    def __init__(self, name, transport):
        super().__init__(name, transport)
        self._profile = {
            "preset": ["PRESET"],
            "select_lte": ["STDSEL LTE"],
            "set_band": ["BAND {band_num}", "DLCHAN {dl_channel}", "ULCHAN {ul_channel}"],
            "set_bandwidth": ["BANDWIDTH {bandwidth_label}"],
            "set_cell_power": ["OLVL {power_dbm:.1f}"],
            "set_sim_model": ["SIMMODELNUM {sim_model}"],
            "set_ext_loss": [
                # 默认按 LTE；WCDMA profile 在 instruments.yaml 覆盖为 DLEXTLOSSW/ULEXTLOSSW
                "EXTLOSSW ON",
                "ULEXTLOSS {ext_loss_ul_db:.0f}",
                "DLEXTLOSS {ext_loss_dl_db:.0f}",
            ],
            "activate_cell": ["CALLPROC ON", "CALLSO"],
            "stop_cell": ["CALLPROC OFF"],
            "start_call": ["CALLSA"],
            "end_call": ["CALLSO"],
            "refresh_call": ["CALLRFR"],
            # 可选：按实验室固件配置截图命令模板
            "save_screen": [],
            "connection_state_query": ["CALLSTAT?"],
            "tx_power_query": ["TXPWR?"],
            "connected_tokens": ["2"],
            # 实验室实测：驻网成功 CALLSTAT=6；应用笔记 Idle(Regist)=2
            "callstat_registered_codes": [2, 6],
            "callstat_registered_code": 2,
            "callstat_idle_code": 1,
            # Desense 默认：TPUT_BLER? 真 BLER（对齐旧 DesenseTest）
            "sensitivity_mode": "bler",
            "sensitivity_settle_s": 2.0,
            "connection_check_timeout_s": 3.0,
            "bler_prepare": [
                "TESTPRM RX_SENS",
                "TPUT_MEAS ON",
                "TPUT_SAMPLE {measurements_per_step}",
            ],
            "bler_measure": ["SWP"],
            "bler_query": ["TPUT_BLER?"],
            "rsrp_query": ["RSRP?"],
            "olvl_floor_dbm": -120.0,
            # 仪表测试模式（CALLSA + TPUT? PER），备用
            "throughput_measurement": {
                "prepare": [
                    "TESTPRM RX_SENS",
                    "TPUT_SAMPLE {measurements_per_step}",
                    "TPUT_EARLY ON",
                ],
                "measure": ["SWP"],
                "bler_query": ["TPUT? PER"],
            },
            "per_query_timeout_s": 5.0,
            "abnormal_retry_count": 2,
            "abnormal_retry_delay_s": 0.5,
            "assume_connected_when_unknown": False,
            "bler_fallback": None,
        }
        self._bler_session_ready = False
        self._gsm_cont_started = False
        self._last_bler_raw: str | None = None
        self._last_bler_abnormal: bool = False
        self._last_gsm_ber_windows: list[dict] = []
        self._last_gsm_ber_sample_bits: int | None = None
        self._current_band: str | None = None
        self._lab_trace: list[dict] | None = None
        self._lab_trace_target: float | None = None

    def _trace_lab(self, command: str, response: str = "", *, ok: bool = True, **extra) -> None:
        if self._lab_trace is None:
            return
        row = {"command": command, "response": response, "ok": ok}
        row.update(extra)
        self._lab_trace.append(row)

    # CALLSTAT 过渡态（手册 LTE 3.6）；起呼/注册过程中可能出现，需继续等
    _TRANSIENT_CALLSTAT = frozenset({3, 4, 5, 13, 14, 15, 16, 17})

    async def configure(self, config: dict) -> None:
        profile = config.get("scpi_profile") or {}
        if isinstance(profile, dict):
            self._profile.update(profile)
        # WCDMA BER：严禁残留 LTE 的 SWP / TPUT_*（否则仪表报 Undefined command）
        if str(self._profile.get("sensitivity_mode", "")).lower() == "ber":
            measure = list(self._profile.get("bler_measure") or [])
            self._profile["bler_measure"] = [
                c
                for c in measure
                if c
                and not re.match(r"^\s*SWP\b", c, re.IGNORECASE)
                and "TPUT" not in c.upper()
                and "TESTPRM" not in c.upper()
            ]
            prepare = list(self._profile.get("bler_prepare") or [])
            self._profile["bler_prepare"] = [
                c
                for c in prepare
                if c
                and not re.match(r"^\s*SWP\b", c, re.IGNORECASE)
                and "TPUT" not in c.upper()
                and "TESTPRM" not in c.upper()
            ]
            if not self._profile.get("bler_query"):
                self._profile["bler_query"] = ["BER?"]

    async def initialize(self) -> None:
        """连接仪表；*CLS 写清状态，*IDN? / CALLSTAT? 探活。"""
        await self.transport.connect()
        probe_timeout = float(self._profile.get("connect_probe_timeout_s", 10.0))
        try:
            await self.transport.write("*CLS")
        except Exception as exc:
            logger.warning("MT8821C *CLS 忽略: %s", exc)
        probes = ["*IDN?", "CALLSTAT?"]
        last_error: Exception | None = None
        for cmd in probes:
            try:
                resp = await asyncio.wait_for(
                    self.transport.query(cmd),
                    timeout=probe_timeout,
                )
                text = (resp or "").strip()
                if not text:
                    continue
                if cmd == "*IDN?":
                    self._idn = text
                else:
                    self._idn = f"{cmd}={text}"
                logger.info("MT8821C 探活成功 [%s] -> %r", cmd, text)
                return
            except Exception as exc:
                last_error = exc
                logger.warning("MT8821C 探活失败 [%s]: %s", cmd, exc)
        raise ConnectionError(
            "仪表 TCP 已连接但无 SCPI 响应。"
            "请确认：① System Config 选 Raw Socket（非 HiSLIP）；"
            "② Remote 灯亮；③ 端口 56001(Phone1) 或 56002(Phone2)；"
            "④ 无其他程序占用连接；⑤ 运行 scripts/raw_socket_diag.py 做底层诊断。"
        ) from last_error

    async def refresh_call_status(self) -> None:
        """清除 UE Report / 呼叫错误码（CALLRFR）。"""
        await self._write_profile("refresh_call")

    async def rebuild_connection(self) -> None:
        """重建仪表 TCP 会话并重新探活。"""
        try:
            await self.transport.disconnect()
        except Exception:
            pass
        await asyncio.sleep(0.5)
        await self.initialize()

    async def teardown_round(self) -> None:
        """轮次间收尾：End Call 回到 Idle(Regist)=2，不关小区（避免 UE 掉网）。"""
        code, _ = await self.query_callstat()
        if code == 6:
            try:
                await self.end_call()
            except Exception as exc:
                logger.warning("MT8821C teardown end_call 忽略: %s", exc)
            await asyncio.sleep(1.5)
        await self.refresh_call_status()
        if await self.wait_for_steady_registered(15.0):
            logger.info("MT8821C teardown_round -> CALLSTATIC=2")
            return
        code, _ = await self.query_callstat()
        logger.warning("MT8821C teardown_round 未回到稳态注册，CALLSTAT=%s", code)

    @staticmethod
    def _band_number(band: str) -> int:
        m = re.match(r"^[BN](\d+)$", band.upper().strip())
        if not m:
            raise ValueError(f"无法解析频段号: {band}")
        return int(m.group(1))

    _WCDMA_BANDIND = {
        1: "AUTO",
        2: "AUTO",
        3: "THREE",
        4: "FOUR",
        5: "FIVE",
        6: "SIX",
        7: "SEVEN",
        8: "EIGHT",
        9: "NINE",
        10: "TEN",
        11: "ELEVEN",
        19: "NINETEEN",
    }

    # 平台 Excel/UI band 名 → MT8821 CTRLBAND/BAND 关键字 + SYSCMB
    _GSM_BAND_MAP = {
        "GSM850": ("GSM850", "DCS1800"),
        "GSM900": ("E-GSM", "DCS1800"),
        "E-GSM": ("E-GSM", "DCS1800"),
        "P-GSM": ("P-GSM", "DCS1800"),
        "R-GSM": ("R-GSM", "DCS1800"),
        "DCS1800": ("DCS1800", "DCS1800"),
        "PCS1900": ("PCS1900", "PCS1900"),
        "GSM1800": ("DCS1800", "DCS1800"),
        "GSM1900": ("PCS1900", "PCS1900"),
    }

    @classmethod
    def _band_indicator(cls, band: str) -> str:
        try:
            return cls._WCDMA_BANDIND.get(cls._band_number(band), "AUTO")
        except ValueError:
            return "AUTO"

    @classmethod
    def _gsm_band_tokens(cls, band: str) -> tuple[str, str]:
        """返回 (CTRLBAND/BAND 关键字, SYSCMB)。"""
        key = str(band or "").strip().upper().replace(" ", "")
        # 兼容 GSM_850 / gsm-850
        key = key.replace("_", "").replace("-", "")
        aliases = {
            "GSM850": "GSM850",
            "GSM900": "GSM900",
            "EGSM": "E-GSM",
            "EGSM900": "E-GSM",
            "PGSM": "P-GSM",
            "PGSM900": "P-GSM",
            "RGSM": "R-GSM",
            "DCS1800": "DCS1800",
            "GSM1800": "DCS1800",
            "PCS1900": "PCS1900",
            "GSM1900": "PCS1900",
        }
        mapped = aliases.get(key, str(band or "").strip().upper())
        return cls._GSM_BAND_MAP.get(mapped, ("GSM850", "DCS1800"))

    def _gsm_ms_power_level(self, band: str, gsm_band: str) -> int:
        """按频段取 MSPWR：850/900 与台面一致；DCS/PCS 用各自最大功率 PCL。"""
        by_band = self._profile.get("ms_power_level_by_band") or {}
        if not isinstance(by_band, dict):
            by_band = {}
        for key in (
            str(band or "").strip().upper(),
            str(gsm_band or "").strip().upper(),
        ):
            if key in by_band and by_band[key] is not None:
                return int(by_band[key])
        return int(self._profile.get("default_ms_power_level", 15))

    def _gsm_setup_kwargs(self, band: str, **extra) -> dict:
        gsm_band, gsm_syscmb = self._gsm_band_tokens(band)
        return {
            "gsm_band": gsm_band,
            "gsm_syscmb": gsm_syscmb,
            "ms_power_level": self._gsm_ms_power_level(band, gsm_band),
            "ilvl_dbm": float(self._profile.get("default_ilvl_dbm", 35.0)),
            "lac": str(self._profile.get("default_lac", "003E")),
            "lbtype": str(self._profile.get("default_lbtype", "FAST")),
            **extra,
        }

    def _is_gsm_profile(self) -> bool:
        rat = str(self._profile.get("select_gsm") or self._profile.get("select_rat") or "")
        return "GSM" in rat.upper() or bool(self._profile.get("default_lbtype"))

    @staticmethod
    def _bandwidth_label(mhz: float) -> str:
        return f"{int(mhz)}MHZ"

    def _default_test_loop_mode(self) -> str:
        mode = str(self._profile.get("default_test_loop_mode") or "MODE1").strip().upper()
        if mode in {"MODE1", "MODE2", "OFF"}:
            return mode
        return "MODE1"

    async def set_technology(self, tech: str) -> None:
        rat = str(tech or "LTE").strip().upper()
        if rat == "LTE":
            ok = await self._write_profile("select_lte")
            if not ok:
                raise RuntimeError("MT8821C STDSEL LTE 失败")
        elif rat == "WCDMA":
            ok = await self._write_profile("select_wcdma")
            if not ok:
                ok = await self._write_profile("select_rat")
            if not ok:
                raise RuntimeError("MT8821C STDSEL WCDMA 失败")
        elif rat == "GSM":
            ok = await self._write_profile("select_gsm")
            if not ok:
                ok = await self._write_profile("select_rat")
            if not ok:
                raise RuntimeError("MT8821C STDSEL GSM 失败")
        else:
            raise ValueError(f"MT8821C 暂不支持制式: {tech}")
        await asyncio.sleep(1.0)

    async def set_band(self, band: str, dl_channel: int, ul_channel: int) -> None:
        self._current_band = band.upper()
        kwargs: dict = {
            "ul_channel": ul_channel,
            "dl_channel": dl_channel,
        }
        if self._is_gsm_profile() or str(band).upper().startswith("GSM") or str(band).upper() in {
            "E-GSM", "P-GSM", "R-GSM", "DCS1800", "PCS1900",
        }:
            kwargs.update(self._gsm_setup_kwargs(band))
            # GSM 模板不需要 band_num；占位避免旧模板炸
            kwargs.setdefault("band_num", 0)
            kwargs.setdefault("band_ind", "AUTO")
        else:
            kwargs.update(
                band_num=self._band_number(band),
                band_ind=self._band_indicator(band),
            )
        await self._write_profile("set_band", **kwargs)

    # -------------------------------------------------------------------------
    # Phase1 标准接口（Instrument Layer）
    # -------------------------------------------------------------------------

    async def connect(self) -> str | None:
        """建立 TCP 连接并查询 *IDN?。"""
        await self.initialize()
        return self._idn

    async def disconnect(self) -> None:
        """断开仪表连接。"""
        await self.close()

    async def set_channel(self, dl_channel: int, ul_channel: int, band: str | None = None) -> None:
        """仅切换 DL/UL 信道（需已知频段）。"""
        band_name = (band or self._current_band or "").upper()
        if not band_name:
            raise ValueError("set_channel 需要 band 参数，或先执行 set_band / apply_full_setup")
        await self.set_band(band_name, dl_channel, ul_channel)

    async def set_loss(self, ul_db: float, dl_db: float) -> None:
        """设置上下行线损。"""
        ok = await self._write_profile(
            "set_ext_loss",
            ext_loss_ul_db=ul_db,
            ext_loss_dl_db=dl_db,
        )
        if not ok:
            raise RuntimeError("MT8821C 线损命令失败")

    async def set_sim(self, sim_model: str) -> None:
        """设置白卡 SIM 型号。"""
        ok = await self._write_profile("set_sim_model", sim_model=sim_model)
        if not ok:
            raise RuntimeError("MT8821C SIMMODELNUM 命令失败")

    async def set_bandwidth(self, bandwidth_mhz: float) -> None:
        """设置小区带宽。WCDMA 无 BANDWIDTH 命令时跳过（profile set_bandwidth=[]）。"""
        cmds = self._render_commands(
            "set_bandwidth",
            bandwidth_label=self._bandwidth_label(bandwidth_mhz),
        )
        if not cmds:
            return
        ok = await self._try_write_many(cmds, label="set_bandwidth")
        if not ok:
            raise RuntimeError("MT8821C BANDWIDTH 命令失败")

    async def start_cell(self) -> None:
        """起小区（CALLPROC ON + CALLSO，进入可注册 Idle）。"""
        ok = await self._write_profile("activate_cell")
        if not ok:
            raise RuntimeError("MT8821C 启动小区失败")
        self._bler_session_ready = False
        self._gsm_cont_started = False

    async def stop_cell(self) -> None:
        """关闭呼叫处理（CALLPROC OFF）。"""
        ok = await self._write_profile("stop_cell")
        if not ok:
            raise RuntimeError("MT8821C 关闭小区失败")
        self._bler_session_ready = False
        self._gsm_cont_started = False

    async def end_call(self) -> None:
        """结束通话（End Call / CALLSO）。"""
        ok = await self._write_profile("end_call")
        if not ok:
            raise RuntimeError("MT8821C End Call 失败（CALLSO）")
        self._bler_session_ready = False
        self._gsm_cont_started = False

    async def save_screen(self, remote_path: str) -> bool:
        """保存仪表屏幕截图到仪表侧路径（命令模板由 scpi_profile.save_screen 提供）。"""
        cmds = self._render_commands("save_screen", remote_path=remote_path)
        if not cmds:
            logger.warning("MT8821C save_screen 未配置 scpi_profile.save_screen，跳过")
            return False
        ok = await self._try_write_many(cmds, label="save_screen")
        return bool(ok)

    async def wait_attach(self, timeout: float = 30.0) -> bool:
        """等待 UE 驻网（CALLSTAT 为已注册码）。"""
        return await self.wait_for_connection(timeout=timeout)

    async def read_rssi(self) -> tuple[int | None, str | None]:
        """读取 RSRP 报告值（RSRP?，不做 dBm 换算）。"""
        return await self.query_rsrp()

    async def read_tx_power(self) -> tuple[float | None, str | None]:
        """读取 UE 发射功率监视值（TXPWR?）。"""
        queries = self._render_commands("tx_power_query") or ["TXPWR?"]
        text = await self._try_query_many(queries)
        level = self._parse_tx_power(text)
        if text is not None:
            logger.info("MT8821C TXPWR? -> %r (level=%s)", text, level)
        return level, text

    @staticmethod
    def is_bler_measurement_valid(bler: float, raw: str | None) -> bool:
        """BLER 读数是否有效（非超时、非 999999、非全程 Fail）。"""
        if raw is None or not str(raw).strip():
            return False
        if "999999" in str(raw):
            return False
        if bler >= 0.9999:
            return False
        return True

    async def set_cell_power(self, power_dbm: float, *, for_sweep: bool = False) -> None:
        """设置下行电平。

        注册/回退 OLVL：走完整 set_cell_power（WCDMA 含 ILVL）。
        灵敏度扫点：for_sweep=True 时只用 OLVL，避免每点重复 ILVL。
        """
        mode = str(self._profile.get("sensitivity_mode", "bler")).lower()
        if for_sweep and mode == "ber" and self._profile.get("set_cell_power_sweep"):
            cmds = self._render_profile_commands(
                self._profile.get("set_cell_power_sweep") or [],
                power_dbm=power_dbm,
            )
            ok = await self._try_write_many(cmds, label="set_cell_power_sweep")
            for cmd in cmds:
                self._trace_lab(cmd, "(write ok)" if ok else "(failed)", ok=ok)
        else:
            kwargs = {"power_dbm": power_dbm}
            if self._is_gsm_profile():
                kwargs.update(self._gsm_setup_kwargs(self._current_band or "GSM850"))
            ok = await self._write_profile("set_cell_power", **kwargs)
            self._trace_lab(
                f"OLVL {float(power_dbm):.1f} (+profile ILVL if any)",
                "(write ok)" if ok else "(failed)",
                ok=ok,
            )
        if not ok:
            raise RuntimeError("MT8821C OLVL 功率命令失败")

    async def is_on_setup(self, setup: InstrumentSetup) -> bool:
        """当前仪表信道配置是否与 setup 一致。"""
        try:
            band_q = (await self.scpi_query("BAND?") or "").strip()
            dl_q = (await self.scpi_query("DLCHAN?") or "").strip()
            ul_q = (await self.scpi_query("ULCHAN?") or "").strip()
        except Exception:
            return False
        return (
            band_q == str(self._band_number(setup.band))
            and dl_q == str(int(setup.dl_channel))
            and ul_q == str(int(setup.ul_channel))
        )

    async def apply_registration_power(
        self,
        power_dbm: float,
        ber_limit_pct: float | None = None,
    ) -> None:
        """对齐分步 W6：OLVL + ILVL（若 profile 有）+ BER_LIMIT（WCDMA）。"""
        await self.set_cell_power(float(power_dbm), for_sweep=False)
        if not self._profile.get("set_ber_limit"):
            return
        pct = (
            float(ber_limit_pct)
            if ber_limit_pct is not None
            else float(self._profile.get("default_ber_limit_pct", 0.1))
        )
        ok = await self._write_profile("set_ber_limit", ber_limit_pct=pct)
        self._trace_lab(
            f"BER_LIMIT {pct}",
            "(write ok)" if ok else "(failed)",
            ok=ok,
        )

    async def apply_full_setup(self, setup: InstrumentSetup, *, reset: bool = True) -> None:
        """按分步 W1–W7 顺序下发配置并启动小区。

        W1 PRESET → W2 STDSEL → W3 SIM → W4 线损 → W5 Band/Chan
        → W6 OLVL+ILVL+BER_LIMIT → W7 CALLPROC ON + CALLSO

        reset=False 时跳过 PRESET，用于同 Band 连续轮次，避免打断 UE 驻网。
        """
        if reset:
            await self._write_profile("preset")
            await asyncio.sleep(2.0)

        await self.set_technology(setup.technology or "LTE")

        if setup.sim_model:
            await self._write_profile("set_sim_model", sim_model=setup.sim_model)

        if setup.ext_loss_ul_db is not None and setup.ext_loss_dl_db is not None:
            await self._write_profile(
                "set_ext_loss",
                ext_loss_ul_db=setup.ext_loss_ul_db,
                ext_loss_dl_db=setup.ext_loss_dl_db,
            )

        self._current_band = setup.band.upper()
        tech = str(setup.technology or "LTE").strip().upper()
        if tech == "GSM" or self._is_gsm_profile():
            await self.set_band(setup.band, setup.dl_channel, setup.ul_channel)
        else:
            await self._write_profile(
                "set_band",
                band_num=self._band_number(setup.band),
                band_ind=self._band_indicator(setup.band),
                ul_channel=setup.ul_channel,
                dl_channel=setup.dl_channel,
            )

        if setup.bandwidth_mhz:
            bw_cmds = self._render_commands(
                "set_bandwidth",
                bandwidth_label=self._bandwidth_label(setup.bandwidth_mhz),
            )
            if bw_cmds:
                await self._write_profile(
                    "set_bandwidth",
                    bandwidth_label=self._bandwidth_label(setup.bandwidth_mhz),
                )

        if setup.output_level_dbm is not None:
            await self.apply_registration_power(
                float(setup.output_level_dbm),
                ber_limit_pct=setup.ber_limit_pct,
            )

        # GSM：LAC 只在初始 setup 写一次，场景恢复功率不再带 LAC，避免通话中改 Location ID 掉话。
        if self._is_gsm_profile() and self._profile.get("set_lac"):
            await self._write_profile(
                "set_lac",
                **self._gsm_setup_kwargs(setup.band or self._current_band or "GSM850"),
            )

        await self.start_cell()
        # 起小区后给 UE 留搜网时间（PRESET 后尤其需要）
        await asyncio.sleep(3.0)

    async def start_call(self) -> None:
        """CALLSA 起呼，进入 Connected / Communication。"""
        ok = await self._write_profile("start_call")
        if not ok:
            raise RuntimeError("MT8821C Start Call 失败（CALLSA）")

    async def enter_loopback(self, test_loop_mode: str | None = None) -> None:
        """WCDMA：TESTMODE；GSM：LOOPBACK ON。"""
        if self._is_gsm_profile():
            ok = await self._write_profile("enter_loopback")
            if not ok:
                raise RuntimeError("MT8821C LOOPBACK ON 失败")
            await asyncio.sleep(0.5)
            return
        mode = str(test_loop_mode or self._default_test_loop_mode()).strip().upper()
        if mode not in {"MODE1", "MODE2", "OFF"}:
            mode = "MODE1"
        ok = await self._write_profile("enter_loopback", test_loop_mode=mode)
        if not ok:
            raise RuntimeError(
                f"MT8821C TESTMODE {mode} 失败（仅允许 Call Proc=Off/Idle 时设置）"
            )
        await asyncio.sleep(0.5)

    async def prepare_bler_measurement(
        self,
        measurements_per_step: int,
        test_loop_mode: str | None = None,
        ber_limit_pct: float | None = None,
    ) -> None:
        """灵敏度测量前置（LTE: RX_SENS+TPUT；WCDMA: BER_LIMIT+BER）。"""
        mode = str(test_loop_mode or self._default_test_loop_mode()).strip().upper()
        if mode not in {"MODE1", "MODE2", "OFF"}:
            mode = "MODE1"
        if ber_limit_pct is None:
            # 默认 0.1%（对应比率目标 0.001）；可用 profile 覆盖
            ber_limit_pct = float(self._profile.get("default_ber_limit_pct", 0.1))
        cmds = self._render_profile_commands(
            self._profile.get("bler_prepare") or [],
            measurements_per_step=measurements_per_step,
            test_loop_mode=mode,
            ber_limit_pct=float(ber_limit_pct),
            lbtype=str(self._profile.get("default_lbtype", "FAST")),
        )
        if not cmds:
            raise RuntimeError("MT8821C 灵敏度测量准备命令为空")
        if not await self._try_write_many(cmds, label="bler_prepare"):
            raise RuntimeError("MT8821C 灵敏度测量准备失败")
        self._bler_session_ready = True
        # GSM：CONTS 须在 Communication 后另开，见 start_bler_continuous()
        if self._is_gsm_profile():
            self._gsm_cont_started = False

    async def start_bler_continuous(self) -> None:
        """GSM：通话已接通后启动 Continuous（仅 CONTS，不重发 LBTYPE/BER_MEAS）。

        Idle 下开 CONTS 再 CALLSA，Continuous 跨呼叫态，G14 扫 OLVL 时易掉话。
        """
        if not self._is_gsm_profile():
            return
        if getattr(self, "_gsm_cont_started", False):
            return
        cmds = self._render_commands("bler_start_continuous") or ["CONTS"]
        if not await self._try_write_many(cmds, label="bler_start_continuous"):
            raise RuntimeError("MT8821C CONTS（接通后）失败")
        for cmd in cmds:
            self._trace_lab(cmd, "(post-call continuous)", ok=True)
        self._gsm_cont_started = True
        await asyncio.sleep(0.5)

    async def read_bler(self, measurements_per_step: int = 100) -> tuple[float, str | None]:
        """执行一次 BLER/BER 测量并返回 (解析值, 原始响应)。"""
        # GSM G13：只读 BER? FAST。禁止 ensure/prepare（会重发 LBTYPE/CONTS，
        # 通话中易把 MS Power 打到噪声底）。请先手动或 G12 开好 Continuous。
        if self._is_gsm_profile():
            if getattr(self, "_bler_session_ready", False) and not getattr(
                self, "_gsm_cont_started", False
            ):
                await self.start_bler_continuous()
            queries = self._render_commands(
                "bler_query", measurements_per_step=measurements_per_step
            ) or ["BER? FAST"]
            text = await self._try_query_many(queries)
            if text is None:
                return self._resolve_bler_fallback(), text
            ber = self._parse_ber_value(text)
            logger.info("MT8821C G13 BER? -> %r (ber=%.6f)", text, ber)
            return ber, text

        await self._ensure_bler_session(measurements_per_step)
        measure_cmds = self._render_profile_commands(
            self._profile.get("bler_measure") or [],
            measurements_per_step=measurements_per_step,
        )
        if measure_cmds:
            await self._try_write_many(measure_cmds, label="bler_measure")
        queries = self._render_commands(
            "bler_query", measurements_per_step=measurements_per_step
        )
        text = await self._try_query_many(queries)
        if text is None:
            bler = self._resolve_bler_fallback()
        else:
            mode = str(self._profile.get("sensitivity_mode", "bler")).lower()
            if mode == "ber":
                bler = self._parse_ber_value(text)
                logger.info("MT8821C BER? -> %r (ber=%.6f)", text, bler)
            else:
                bler = self._parse_bler_value(text)
                logger.info("MT8821C TPUT_BLER? -> %r (bler=%.4f)", text, bler)
        return bler, text

    async def _ensure_bler_session(
        self,
        measurements_per_step: int,
        ber_limit_pct: float | None = None,
        test_loop_mode: str | None = None,
    ) -> None:
        if self._bler_session_ready:
            return
        mode = str(self._profile.get("sensitivity_mode", "bler")).lower()
        # WCDMA BER：应在 Test Loop 已接通后测；勿再发 CALLSA / LTE SWP
        if mode != "ber" and self._profile.get("start_call"):
            await self._write_profile("start_call")
            await asyncio.sleep(1.0)
        await self.prepare_bler_measurement(
            measurements_per_step,
            test_loop_mode=test_loop_mode,
            ber_limit_pct=ber_limit_pct,
        )

    async def wait_for_connection(self, timeout: float = 10.0) -> bool:
        queries = self._render_commands("connection_state_query")
        if not queries:
            return bool(self._profile.get("assume_connected_when_unknown", False))
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            text = await self._try_query_many(queries)
            code = self._parse_callstat(text)
            if code is not None:
                logger.info("MT8821C CALLSTAT? -> %r (code=%s)", text, code)
            if self._is_registered_callstat(code):
                return True
            await asyncio.sleep(0.5)
        return bool(self._profile.get("assume_connected_when_unknown", False))

    async def query_callstat(self) -> tuple[int | None, str | None]:
        """读取 CALLSTAT 原始响应与解析后的状态码。"""
        queries = self._render_commands("connection_state_query")
        text = await self._try_query_many(queries)
        return self._parse_callstat(text), text

    async def query_callstatic(self) -> tuple[int | None, str | None]:
        """读取稳态呼叫状态。

        LTE 用 CALLSTATIC?；WCDMA 手册无此命令，改走 CALLSTAT?，避免 Undefined command。
        """
        if self._profile.get("use_callstatic") is False:
            return await self.query_callstat()
        text = await self._try_query_many(["CALLSTATIC?"])
        return self._parse_callstat(text), text

    async def wait_for_steady_registered(self, timeout: float = 30.0) -> bool:
        """等待稳态已注册 Idle（LTE/WCDMA≈2；GSM Idle=1，读 profile）。"""
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            static, _ = await self.query_callstatic()
            if self._is_registered_callstat(static):
                return True
            await asyncio.sleep(0.5)
        return False

    async def wait_for_connected(self, timeout: float = 30.0) -> bool:
        """等待 Connected / Communication / Loop Mode（码表来自 profile）。"""
        connected_codes = self._connected_callstat_codes()
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            static, _ = await self.query_callstatic()
            if static in connected_codes:
                return True
            dynamic, _ = await self.query_callstat()
            if dynamic in connected_codes:
                return True
            if dynamic in self._TRANSIENT_CALLSTAT:
                await asyncio.sleep(0.5)
                continue
            await asyncio.sleep(0.5)
        return False

    def _connected_callstat_codes(self) -> set[int]:
        codes = self._profile.get("callstat_connected_codes")
        if isinstance(codes, list) and codes:
            return {int(c) for c in codes}
        return {6}

    def _loop_mode_callstat_codes(self, test_loop_mode: str | None = None) -> set[int]:
        """按 TESTMODE 返回目标 Loop Mode CALLSTAT 码（排除语音 Communication=6）。"""
        mode = str(test_loop_mode or self._default_test_loop_mode()).strip().upper()
        if mode == "MODE2":
            codes = self._profile.get("callstat_loop_mode2_codes") or [10, 11, 12]
        elif mode == "MODE1":
            codes = self._profile.get("callstat_loop_mode1_codes") or [7, 8, 9]
        else:
            # OFF=语音：Communication
            return {int(self._profile.get("callstat_voice_code", 6))}
        return {int(c) for c in codes}

    def _is_registered_callstat(self, code: int | None) -> bool:
        if code is None:
            return False
        codes = self._profile.get("callstat_registered_codes")
        if isinstance(codes, list) and codes:
            return code in {int(c) for c in codes}
        registered = int(self._profile.get("callstat_registered_code", 2))
        return code == registered

    @staticmethod
    def _parse_callstat(text: str | None) -> int | None:
        if not text:
            return None
        raw = text.strip()
        if raw.isdigit():
            return int(raw)
        match = re.search(r"(?:CALLSTAT\s*)?(-?\d+)\s*$", raw, re.IGNORECASE)
        if match:
            return int(match.group(1))
        for token in raw.replace(",", " ").split():
            if token.lstrip("+-").isdigit():
                return int(token)
        return None

    def _build_search_config(
        self,
        *,
        mode: str,
        target_bler: float,
        start_power: float,
        floor_dbm: float,
        coarse_step: float,
        debounce_repeat_count: int,
        skip_fine_on_first_fail_no_pass: bool = False,
    ) -> SearchConfig:
        """从 scpi_profile 组装 SearchConfig；未配置的项保持各制式原有默认行为。"""
        profile = self._profile
        fine_step = float(profile.get("sensitivity_fine_step_db", 0.2))
        max_fine_steps = int(profile.get("sensitivity_max_fine_steps", 5))

        if "search_debounce_repeat_count" in profile:
            repeat_count = max(1, min(3, int(profile["search_debounce_repeat_count"])))
        elif mode == "ber":
            repeat_count = max(1, min(3, int(debounce_repeat_count or 1)))
        else:
            repeat_count = max(2, min(3, int(debounce_repeat_count or 3)))

        gray_low = float(profile.get("bler_gray_low", 0.04))
        gray_high = float(profile.get("bler_gray_high", 0.06))

        if "spike_probe_enabled" in profile:
            spike_enabled = bool(profile["spike_probe_enabled"])
        else:
            spike_enabled = True

        return SearchConfig(
            target_bler=target_bler,
            upper_limit=float(start_power),
            lower_limit=float(floor_dbm),
            coarse_step=float(coarse_step),
            fine_step=fine_step,
            binary_threshold_db=float(profile.get("search_binary_threshold_db", 0.2)),
            debounce_repeat_count=repeat_count,
            first_fail_retest=bool(profile.get("search_first_fail_retest", True)),
            max_fine_steps=max_fine_steps,
            gray_low=gray_low,
            gray_high=gray_high,
            spike_probe_enabled=spike_enabled,
            spike_pass_max=float(profile.get("spike_pass_max", 0.05)),
            spike_fail_min=float(profile.get("spike_fail_min", 0.35)),
            spike_jump_min=float(profile.get("spike_jump_min", 0.30)),
            spike_same_power_retries=int(profile.get("spike_same_power_retries", 2)),
            max_spike_revokes=int(profile.get("max_spike_revokes", 5)),
            skip_fine_on_first_fail_no_pass=skip_fine_on_first_fail_no_pass,
        )

    async def measure_sensitivity(
        self,
        target_bler: float = 0.05,
        start_power: float = -80.0,
        stop_power: float = -120.0,
        step: float = 1.0,
        measurements_per_step: int = 200,
        debounce_repeat_count: int = 3,
        progress_callback=None,
        on_point_recorded=None,
        before_step=None,
        skip_fine_on_first_fail_no_pass: bool = False,
    ) -> SensitivityResult:
        mode = str(self._profile.get("sensitivity_mode", "bler")).lower()
        if mode == "throughput":
            measure_step = self._measure_step_throughput
        elif mode in {"bler", "ber"}:
            measure_step = self._measure_step_bler
        else:
            measure_step = self._measure_step_connection

        self._lab_trace = []
        self._lab_trace_target = float(target_bler)
        if mode == "ber" and self._profile.get("ber_poll_during_sample", False):
            ber_style = "Continuous poll BER? during sample (early-fail)"
        elif mode == "ber":
            ber_style = "Continuous(BER_MEAS restart/point)"
        else:
            ber_style = "LTE SWP/TPUT"
        self._trace_lab(
            "# WCDMA/LTE sensitivity sweep start",
            (
                f"mode={mode} target={target_bler} ({target_bler * 100:.4g}%) "
                f"start={start_power} step={step} ber_style={ber_style}"
            ),
            ok=True,
        )

        if mode in {"bler", "ber"}:
            # GSM：通话中禁止自动 prepare（会重发 LBTYPE/BER_MEAS/CONTS，MS Power 易掉底）。
            # 分步请先 G12；矩阵路径应在起呼后显式 prepare 一次并置 _bler_session_ready。
            if self._is_gsm_profile():
                if not getattr(self, "_bler_session_ready", False):
                    self._trace_lab(
                        "# gsm skip auto-prepare",
                        (
                            "ber session not ready, but mid-call prepare is forbidden; "
                            "expect G10 Idle prepare then G12 post-call CONTS"
                        ),
                        ok=False,
                    )
                elif not getattr(self, "_gsm_cont_started", False):
                    # G14：若 G12 未开 CONTS（例如手动接听后直接扫），此处补一次
                    await self.start_bler_continuous()
            else:
                ber_limit_pct = (
                    round(float(target_bler) * 100.0, 4) if mode == "ber" else None
                )
                await self._ensure_bler_session(
                    measurements_per_step,
                    ber_limit_pct=ber_limit_pct,
                )

        floor_dbm = float(self._profile.get("olvl_floor_dbm", stop_power))
        coarse_step = float(step or 2.0)
        settle_s = float(self._profile.get("sensitivity_settle_s", 1.0))
        search_config = self._build_search_config(
            mode=mode,
            target_bler=target_bler,
            start_power=float(start_power),
            floor_dbm=floor_dbm,
            coarse_step=coarse_step,
            debounce_repeat_count=debounce_repeat_count,
            skip_fine_on_first_fail_no_pass=skip_fine_on_first_fail_no_pass,
        )
        repeat_count = search_config.debounce_repeat_count

        async def measure_at(power: float) -> dict:
            if before_step:
                await before_step()
            return await self._measure_point(
                power, measure_step, measurements_per_step, settle_s
            )

        async def measure_debounced(power: float) -> dict:
            if before_step:
                await before_step()
            return await self._measure_point_debounced(
                power,
                measure_step,
                measurements_per_step,
                settle_s,
                repeat_count,
                target_bler,
            )

        engine = SearchEngine()
        search_result = await engine.search(
            measure_at,
            measure_debounced=measure_debounced,
            pass_condition=lambda b: b < target_bler,
            upper_limit=float(start_power),
            lower_limit=floor_dbm,
            config=search_config,
            progress_callback=progress_callback,
            on_point_recorded=on_point_recorded,
        )
        self._validate_sweep(mode, search_result.sweep_data, target_bler)

        logger.info(
            "灵敏度扫频结束：target=%.2f%% sensitivity(PASS)=%.1f dBm, rsrp_report=%s",
            target_bler * 100,
            search_result.sensitivity,
            f"{search_result.sensitivity_rsrp_report:.1f}"
            if search_result.sensitivity_rsrp_report is not None
            else "N/A",
        )
        self._trace_lab(
            "# sweep done",
            (
                f"sensitivity={search_result.sensitivity:.1f} dBm "
                f"achieved_ber={search_result.bler} points={len(search_result.sweep_data)}"
            ),
            ok=True,
        )
        trace = list(self._lab_trace or [])
        self._lab_trace = None
        self._lab_trace_target = None
        return SensitivityResult(
            sensitivity_dbm=search_result.sensitivity,
            target_bler=search_result.target_bler,
            achieved_bler=search_result.bler,
            sweep_data=search_result.sweep_data,
            measurement_time_s=search_result.measurement_time_s,
            sensitivity_rsrp_report=search_result.sensitivity_rsrp_report,
            scpi_trace=trace,
        )

    async def query_rsrp(self) -> tuple[int | None, str | None]:
        """查询 UE 上报 RSRP。返回 (报告码 0–97, 原始响应)。"""
        if self._profile.get("skip_rsrp_query"):
            return None, None
        queries = self._render_commands("rsrp_query") or ["RSRP?"]
        if not queries:
            return None, None
        text = await self._try_query_many(queries)
        report = self._parse_rsrp(text)
        if text is not None:
            logger.info("MT8821C RSRP? -> %r (report=%s)", text, report)
        return report, text

    @staticmethod
    def _parse_tx_power(text: str | None) -> float | None:
        """解析 TXPWR? 返回值（仪表 unit level）。"""
        if not text:
            return None
        raw = text.strip()
        if not raw or "999999" in raw:
            return None
        try:
            token = raw.split(",")[0].strip()
            return float(token)
        except ValueError:
            match = re.search(r"-?\d+(?:\.\d+)?", raw)
            return float(match.group(0)) if match else None

    @staticmethod
    def _parse_rsrp(text: str | None) -> int | None:
        """解析 RSRP? 报告值（0~97），不做单位换算。"""
        if not text:
            return None
        raw = text.strip()
        if not raw or "999999" in raw:
            return None
        # 常见：value1 或 value1,value2,receive
        token = raw.split(",")[0].strip()
        try:
            report = int(float(token))
        except ValueError:
            match = re.search(r"-?\d+", raw)
            if not match:
                return None
            report = int(match.group(0))
        if report < 0 or report > 97:
            return None
        return report

    async def _assess_link_during_sweep(
        self, *, known_callstat: int | None = None
    ) -> dict:
        """探底每点门禁：呼叫须在可测态；可选检查 TXPWR。

        GSM：可传入 BER 读完后那一次 CALLSTAT，避免每点再重复查询。
        """
        if self._is_gsm_profile() and known_callstat is not None:
            static = known_callstat
            callstat = known_callstat
        else:
            static, _ = await self.query_callstatic()
            callstat, _ = await self.query_callstat()
        connected_codes = self._connected_callstat_codes()
        in_call = (
            (static in connected_codes if static is not None else False)
            or (callstat in connected_codes if callstat is not None else False)
        )

        tx_pwr = None
        tx_raw = None
        tx_ok = True
        if not self._profile.get("skip_tx_power_guard"):
            tx_queries = self._render_commands("tx_power_query")
            if tx_queries:
                tx_pwr, tx_raw = await self.read_tx_power()
                min_tx = float(self._profile.get("min_tx_power_dbm", -50.0))
                tx_ok = tx_pwr is not None and tx_pwr > min_tx

        link_lost = False
        reason: str | None = None
        if not in_call:
            link_lost = True
            reason = f"呼叫已断开 CALLSTATIC={static} CALLSTAT={callstat}"
        elif not tx_ok:
            link_lost = True
            reason = f"UE POWER 过低 txpwr={tx_pwr} dBm"

        if link_lost:
            logger.warning("探底链路门禁触发: %s", reason)

        return {
            "callstatic": static,
            "callstat": callstat,
            "tx_power_dbm": tx_pwr,
            "tx_power_raw": tx_raw,
            "link_lost": link_lost,
            "link_abort_reason": reason,
            "registered": in_call and tx_ok,
        }

    async def _measure_point(
        self,
        power_dbm: float,
        measure_step,
        measurements_per_step: int,
        settle_s: float,
    ) -> dict:
        retries = max(0, int(self._profile.get("abnormal_retry_count", 2)))
        retry_delay_s = float(self._profile.get("abnormal_retry_delay_s", 0.5))
        bler = 1.0
        callstat = None
        registered = False
        retried = 0
        for attempt in range(retries + 1):
            await self.set_cell_power(power_dbm, for_sweep=True)
            await asyncio.sleep(settle_s)
            try:
                bler, callstat, registered = await self._measure_step_with_state(
                    measure_step, measurements_per_step
                )
                # BLER 模式下，原始返回 999999 视为异常点，自动重测
                if (
                    measure_step is self._measure_step_bler
                    and self._last_bler_abnormal
                    and attempt < retries
                ):
                    retried += 1
                    await asyncio.sleep(retry_delay_s)
                    continue
                break
            except Exception:
                if attempt >= retries:
                    raise
                retried += 1
                await asyncio.sleep(retry_delay_s)
        # GSM：复用 BER 后那一次 CALLSTAT，不再额外查 2~5 次。
        link = await self._assess_link_during_sweep(
            known_callstat=callstat if self._is_gsm_profile() else None
        )
        rsrp_report, rsrp_raw = await self.query_rsrp()
        registered = bool(link["registered"])
        if measure_step is self._measure_step_bler:
            registered = registered and bler < 1.0
        elif measure_step is self._measure_step_connection:
            registered = registered and bool(callstat is not None and self._is_registered_callstat(callstat))

        # GSM：弱场 Communication→Idle 先标 call_dropped + BER=1.0。
        # SearchEngine 若判定「未摸到 BER 门限就掉线」会升为 LinkLost 重测；
        # 若上一 PASS 已接近门限，则当作该点 FAIL 继续探底。
        link_lost = bool(link.get("link_lost", False))
        call_dropped = False
        drop_reason = link.get("link_abort_reason")
        if (
            link_lost
            and self._is_gsm_profile()
            and bool(self._profile.get("call_drop_as_ber_fail", True))
        ):
            call_dropped = True
            link_lost = False
            bler = 1.0
            self._trace_lab(
                "# gsm call drop as ber fail",
                str(drop_reason or "CALLSTAT left Communication"),
                ok=True,
                parsed_ber=1.0,
            )

        return {
            "power_dbm": round(power_dbm, 1),
            "bler": bler,
            "subframes": measurements_per_step,
            "callstat": callstat if callstat is not None else link.get("callstat"),
            "registered": registered and not call_dropped,
            "rsrp_report": rsrp_report,
            "rsrp_raw": rsrp_raw,
            "retry_count": retried,
            "bler_raw": self._last_bler_raw,
            "bler_abnormal": self._last_bler_abnormal,
            "ber_windows": list(self._last_gsm_ber_windows)
            if self._is_gsm_profile()
            else None,
            "ber_valid_sample_bits": self._last_gsm_ber_sample_bits
            if self._is_gsm_profile()
            else None,
            "callstatic": link.get("callstatic"),
            "tx_power_dbm": link.get("tx_power_dbm"),
            "tx_power_raw": link.get("tx_power_raw"),
            "link_lost": link_lost,
            "link_abort_reason": None if call_dropped else drop_reason,
            "call_dropped": call_dropped,
            "call_drop_reason": drop_reason if call_dropped else None,
        }

    async def _measure_point_debounced(
        self,
        power_dbm: float,
        measure_step,
        measurements_per_step: int,
        settle_s: float,
        repeat_count: int,
        target_bler: float,
    ) -> dict:
        """同一功率点防抖复测，返回平均 BLER 与 all_fail/has_pass 判定。"""
        samples: list[float] = []
        rsrp_values: list[float] = []
        last_point: dict | None = None
        all_fail = True
        has_pass = False
        for _ in range(max(1, repeat_count)):
            p = await self._measure_point(
                power_dbm, measure_step, measurements_per_step, settle_s
            )
            last_point = p
            if p.get("link_lost") or p.get("call_dropped"):
                break
            b = float(p["bler"])
            samples.append(b)
            if p.get("rsrp_report") is not None:
                rsrp_values.append(float(p["rsrp_report"]))
            if b < target_bler:
                all_fail = False
                has_pass = True
        if last_point is None:
            return {
                "power_dbm": round(power_dbm, 1),
                "bler": 1.0,
                "samples": [],
                "all_fail": True,
                "has_pass": False,
                "rsrp_report": None,
                "rsrp_raw": None,
            }
        avg_bler = sum(samples) / len(samples) if samples else float(last_point["bler"])
        avg_rsrp = round(sum(rsrp_values) / len(rsrp_values), 1) if rsrp_values else last_point.get("rsrp_report")
        return {
            **last_point,
            "bler": avg_bler,
            "samples": samples,
            "all_fail": all_fail,
            "has_pass": has_pass,
            "rsrp_report": avg_rsrp,
        }

    async def _measure_step_with_state(
        self,
        measure_step,
        measurements_per_step: int,
    ) -> tuple[float, int | None, bool]:
        if measure_step is self._measure_step_connection:
            code, raw = await self.query_callstat()
            registered = self._is_registered_callstat(code)
            logger.info("MT8821C sweep CALLSTAT? -> %r (code=%s)", raw, code)
            if registered:
                bler = float(self._profile.get("connected_bler_proxy", 0.0))
            else:
                bler = float(self._profile.get("disconnected_bler_proxy", 1.0))
            return bler, code, registered

        bler = await measure_step(measurements_per_step)
        connected_codes = self._connected_callstat_codes()
        # GSM：CALLSTAT 只在 BER? 后查一次（见 _measure_step_bler），此处复用。
        if self._is_gsm_profile():
            callstat = getattr(self, "_last_measure_callstat", None)
            in_call = callstat in connected_codes if callstat is not None else False
            return bler, callstat, in_call and bler < 1.0
        static, _ = await self.query_callstatic()
        callstat, _ = await self.query_callstat()
        in_call = (
            (static in connected_codes if static is not None else False)
            or (callstat in connected_codes if callstat is not None else False)
        )
        return bler, callstat or static, in_call and bler < 1.0

    async def _measure_step_connection(self, _measurements_per_step: int) -> float:
        """遗留模式：以 CALLSTAT? 驻网状态代理 BLER（非 Desense 正式路径）。"""
        timeout = float(self._profile.get("connection_check_timeout_s", 3.0))
        connected = await self.wait_for_connection(timeout=timeout)
        if connected:
            return float(self._profile.get("connected_bler_proxy", 0.0))
        return float(self._profile.get("disconnected_bler_proxy", 1.0))

    def _validate_sweep(
        self, mode: str, sweep_data: list[dict], target_bler: float
    ) -> None:
        if not sweep_data:
            raise RuntimeError("灵敏度扫频无数据")
        if mode == "connection":
            registered_points = [p for p in sweep_data if p.get("registered")]
            if len(registered_points) == len(sweep_data):
                raise RuntimeError(
                    "灵敏度扫频全程判定为驻网，未观察到掉网点；"
                    "请确认手机已插白卡、仪表已连上且 CALLSTAT? 有效"
                )
            if not registered_points:
                raise RuntimeError("灵敏度扫频全程未驻网，测量无效")
            return
        if mode == "bler" or mode == "ber":
            blers = [p["bler"] for p in sweep_data]
            label = "BER" if mode == "ber" else "BLER"
            if all(b >= 0.99 for b in blers):
                raise RuntimeError(
                    f"{label} 扫频全程接近 100%，请确认已起呼并完成测量准备且手机已注网"
                )
            link_lost_pts = [p for p in sweep_data if p.get("link_lost")]
            if link_lost_pts:
                first_lost = link_lost_pts[0]
                idx = sweep_data.index(first_lost)
                prior = sweep_data[:idx]
                if not prior or all(p["bler"] <= target_bler for p in prior):
                    raise RuntimeError(
                        f"探底中链路失效而未观察到 {label} FAIL: {first_lost.get('link_abort_reason')}"
                    )
            if all(b <= target_bler for b in blers):
                raise RuntimeError(
                    f"{label} 全程低于目标且扫至功率下限，未找到有效 FAIL 边界，灵敏度结果无效"
                )
            return

    async def _measure_step_throughput(self, measurements_per_step: int) -> float:
        """仪表测试模式：按应用笔记用 TPUT? PER 换算等效 BLER。"""
        tp = self._profile.get("throughput_measurement") or {}
        for key in ("prepare", "measure"):
            cmds = self._render_profile_commands(
                tp.get(key) or [], measurements_per_step=measurements_per_step
            )
            if not await self._try_write_many(cmds, label=f"throughput_{key}"):
                logger.warning("MT8821C 吞吐量测量写命令部分失败: %s", key)

        queries = self._render_profile_commands(
            tp.get("bler_query") or ["TPUT? PER"],
            measurements_per_step=measurements_per_step,
        )
        text = await self._try_query_many(queries)
        if text is None:
            return self._resolve_bler_fallback()
        return self._throughput_text_to_bler(text)

    async def _wait_ber_samples(self, sample_target: int) -> str | None:
        """Continuous 重启后等待采样。

        ber_wait_full_sample=true：等到 BERTRANSMIT≈Number of Sample（更准更慢）
        默认 false：短稳定等待后读 BER?（Continuous 重启积分窗，适合探底扫功率）
        """
        if not self._profile.get("ber_wait_full_sample", False):
            settle = max(0.0, float(self._profile.get("ber_point_settle_s", 2.0)))
            if settle > 0:
                await asyncio.sleep(settle)
                self._trace_lab(
                    "# ber continuous settle",
                    f"sleep {settle:.1f}s (not full {sample_target} bits)",
                    ok=True,
                )
            return None

        sample_target = max(1, int(sample_target))
        timeout_s = min(90.0, max(3.0, sample_target / 2000.0 * 8.0))
        deadline = time.monotonic() + timeout_s
        last_tx: str | None = None
        while time.monotonic() < deadline:
            last_tx = await self._try_query_many(["BERTRANSMIT?"])
            if last_tx:
                try:
                    tx = float(str(last_tx).split(",")[0].strip())
                    self._trace_lab("BERTRANSMIT?", str(last_tx).strip(), ok=True)
                    if tx >= sample_target * 0.95:
                        return last_tx
                except ValueError:
                    pass
            await asyncio.sleep(0.5)
        if last_tx:
            self._trace_lab("BERTRANSMIT?", f"{last_tx} (timeout wait)", ok=True)
        else:
            self._trace_lab("BERTRANSMIT?", "(no response, fallback settle)", ok=False)
            await asyncio.sleep(min(5.0, timeout_s))
        return last_tx

    def _parse_ber_progress_count(self, text: str | None) -> float:
        """解析 BERRECEIVE?/BERTRANSMIT? 首个累计比特数。"""
        if not text:
            return 0.0
        try:
            return float(str(text).split(",")[0].strip())
        except ValueError:
            floats = re.findall(r"-?\d+(?:\.\d+)?", str(text))
            if floats:
                return float(floats[-1])
        return 0.0

    async def _sync_gsm_ber_sample_window(self, sample_target: int) -> None:
        """改 OLVL 后不重启 BER_MEAS：丢掉当前可能混功率的积分窗，对齐到下一完整窗起点。

        Continuous 已在 prepare 打开；此处只读 BERRECEIVE? 等待窗边界。
        """
        sample_target = max(1, int(sample_target))
        progress_query = str(
            self._profile.get("ber_progress_query") or "BERRECEIVE? FAST"
        ).strip()
        interval = max(0.05, float(self._profile.get("ber_poll_interval_s", 0.2)))
        timeout_s = min(60.0, max(6.0, sample_target / 1500.0 * 6.0))
        deadline = time.monotonic() + timeout_s
        self._trace_lab(
            "# gsm ber sync window",
            (
                f"no CONTS/BER_MEAS restart; wait current window end then new window "
                f"sample={sample_target} timeout={timeout_s:.1f}s"
            ),
            ok=True,
        )

        last_rx = 0.0
        saw_near_full = False
        while time.monotonic() < deadline:
            if hasattr(self, "query_callstat"):
                code, _ = await self.query_callstat()
                connected = self._connected_callstat_codes()
                if code is not None and code not in connected:
                    self._trace_lab(
                        "CALLSTAT?",
                        f"{code} (abort sync: left Communication before sweep)",
                        ok=False,
                    )
                    return
            raw = await self._try_query_many([progress_query])
            rx = self._parse_ber_progress_count(raw)
            if last_rx >= sample_target * 0.5 and rx < max(50.0, last_rx * 0.3):
                self._trace_lab(
                    progress_query,
                    f"{(raw or '').strip()} (window rolled, new sample started)",
                    ok=True,
                )
                return
            if rx >= sample_target * 0.90:
                saw_near_full = True
                self._trace_lab(
                    progress_query,
                    f"{(raw or '').strip()} (current window near full)",
                    ok=True,
                )
                break
            last_rx = rx
            await asyncio.sleep(interval)

        while time.monotonic() < deadline:
            if hasattr(self, "query_callstat"):
                code, _ = await self.query_callstat()
                connected = self._connected_callstat_codes()
                if code is not None and code not in connected:
                    self._trace_lab(
                        "CALLSTAT?",
                        f"{code} (abort sync: left Communication before sweep)",
                        ok=False,
                    )
                    return
            raw = await self._try_query_many([progress_query])
            rx = self._parse_ber_progress_count(raw)
            if rx < sample_target * 0.15 or (saw_near_full and rx + 1.0 < last_rx):
                self._trace_lab(
                    progress_query,
                    f"{(raw or '').strip()} (new window started)",
                    ok=True,
                )
                return
            last_rx = rx
            await asyncio.sleep(interval)

        self._trace_lab(
            "# gsm ber sync window",
            "timeout waiting window boundary; continue poll anyway",
            ok=False,
        )

    async def _poll_ber_during_sample(
        self, sample_target: int
    ) -> tuple[float, str | None, bool]:
        """Continuous 采样窗内快速 BER?：任一次超门限即 early-fail。

        返回 (ber, raw, early_fail)。
        """
        target = self._lab_trace_target
        if target is None:
            target = 0.001
        sample_target = max(1, int(sample_target))
        interval = max(0.05, float(self._profile.get("ber_poll_interval_s", 0.2)))
        min_tx = max(0, int(self._profile.get("ber_poll_min_transmit", 100)))
        timeout_s = min(120.0, max(8.0, sample_target / 1500.0 * 10.0))
        deadline = time.monotonic() + timeout_s
        queries = self._render_commands(
            "bler_query", measurements_per_step=sample_target
        ) or ["BER?"]

        self._trace_lab(
            "# ber poll during sample",
            (
                f"target={target} sample={sample_target} "
                f"interval={interval:.2f}s min_tx={min_tx} timeout={timeout_s:.1f}s"
            ),
            ok=True,
        )

        last_text: str | None = None
        last_ber = 0.0
        max_ber = 0.0
        poll_n = 0
        last_tx = 0.0
        # WCDMA：BERTRANSMIT?；GSM：BERRECEIVE? FAST（手册 GSM 4.7 Received bits）
        is_gsm = self._is_gsm_profile()
        if is_gsm:
            # GSM：禁止用 BERRECEIVE? 盯进度（通话中高频查询易掉话）；只读 BER?。
            progress_query = ""
        elif self._profile.get("skip_ber_transmit_query"):
            progress_query = ""
        else:
            progress_query = str(
                self._profile.get("ber_progress_query") or "BERTRANSMIT?"
            ).strip()

        if is_gsm:
            self._trace_lab(
                "# gsm ber poll",
                f"progress=(disabled) query={queries[0]} (BER? only, no BERRECEIVE?)",
                ok=True,
            )

        while time.monotonic() < deadline:
            tx_raw = None
            if progress_query:
                tx_raw = await self._try_query_many([progress_query])
                if tx_raw:
                    last_tx = self._parse_ber_progress_count(tx_raw)

            text = await self._try_query_many(queries)
            poll_n += 1
            if text is None:
                await asyncio.sleep(interval)
                continue
            if "999999" in str(text):
                self._trace_lab(
                    queries[0],
                    f"poll#{poll_n} raw={text!r} rx≈{last_tx:.0f} (abnormal skip)",
                    ok=False,
                )
                await asyncio.sleep(interval)
                continue

            ber = self._parse_ber_value(text)
            last_text = text
            last_ber = ber
            max_ber = max(max_ber, ber)
            gate_ready = last_tx >= float(min_tx)
            exceeded = gate_ready and ber >= target
            self._trace_lab(
                queries[0],
                (
                    f"poll#{poll_n} raw={text!r} ber={ber:.6f} ({ber * 100:.4g}%) "
                    f"rx≈{last_tx:.0f}/{sample_target} "
                    f"gate_ready={gate_ready} fail={exceeded}"
                ),
                ok=True,
                parsed_ber=ber,
                target_ber=target,
                passed=not exceeded if gate_ready else None,
            )
            if exceeded:
                logger.info(
                    "MT8821C BER early-fail poll#%s ber=%.6f rx≈%.0f target=%.6f",
                    poll_n,
                    ber,
                    last_tx,
                    target,
                )
                return ber, last_text, True

            if last_tx >= sample_target * 0.95:
                self._trace_lab(
                    progress_query or "# sample complete",
                    f"{tx_raw} (sample complete, max_ber={max_ber:.6f})",
                    ok=True,
                )
                return last_ber, last_text, False

            await asyncio.sleep(interval)

        self._trace_lab(
            "# ber poll timeout",
            f"polls={poll_n} last_rx≈{last_tx:.0f} last_ber={last_ber:.6f}",
            ok=False,
        )
        if last_text is None:
            raise RuntimeError("BER 采样窗轮询超时且无有效 BER?")
        # 超时仍按末次 BER 判定（与 sweep pass_condition 一致）
        return last_ber, last_text, last_ber >= target

    async def _measure_gsm_ber_windows(self, sample_target: int) -> float:
        """以完整 GSM BER 窗口聚合一个 OLVL 点，且不在通话中重配测量状态。"""
        sample_target = max(1, int(sample_target))
        window_count = max(1, int(self._profile.get("gsm_ber_window_count", 3)))
        completion_ratio = min(
            1.0,
            max(0.5, float(self._profile.get("gsm_ber_window_completion_ratio", 0.95))),
        )
        completion_bits = max(1, int(sample_target * completion_ratio))
        poll_s = max(0.25, float(self._profile.get("gsm_ber_window_poll_interval_s", 0.75)))
        timeout_s = max(
            5.0,
            float(self._profile.get("gsm_ber_window_timeout_s", 30.0)),
        )
        progress_query = str(
            self._profile.get("ber_progress_query") or "BERRECEIVE? FAST"
        ).strip()
        error_query = str(
            self._profile.get("ber_error_count_query") or "BERCNT? FAST"
        ).strip()
        ber_query = (
            self._render_commands("bler_query", measurements_per_step=sample_target)
            or ["BER? FAST"]
        )[0]
        window_start_cmds = self._render_commands(
            "gsm_ber_window_start", measurements_per_step=sample_target
        )
        windows: list[dict] = []
        self._last_gsm_ber_windows = []
        self._last_gsm_ber_sample_bits = None
        self._last_bler_abnormal = False

        self._trace_lab(
            "# gsm BER windowed sampling",
            (
                f"windows={window_count} target_bits={sample_target} "
                f"completion_bits={completion_bits} poll={poll_s:.2f}s "
                f"timeout/window={timeout_s:.1f}s; "
                f"window_start={window_start_cmds or ['reuse_current_window']}"
            ),
            ok=True,
        )

        for window_index in range(1, window_count + 1):
            code, raw_cs = await self.query_callstat()
            if code not in self._connected_callstat_codes():
                raise RuntimeError(
                    "GSM BER 采样窗开始前已离开 Communication: "
                    f"CALLSTAT={code} raw={raw_cs!r}"
                )

            # BERRECEIVE? FAST 是“当前固定样本窗的已收 bit 数”，达到
            # BER_SAMPLE 后会保持在该值而不是持续累加。因此每窗必须重新
            # 启动 BER 计量；否则从 10000 开始等待增量必然超时。
            if window_start_cmds:
                if not await self._try_write_many(
                    window_start_cmds, label="gsm_ber_window_start"
                ):
                    raise RuntimeError(
                        f"GSM BER 采样窗 {window_index} 启动失败: "
                        f"{window_start_cmds!r}"
                    )
                for cmd in window_start_cmds:
                    self._trace_lab(
                        cmd, f"(window {window_index} start)", ok=True
                    )

            start_rx_raw = await self._try_query_many([progress_query])
            start_err_raw = await self._try_query_many([error_query])
            start_rx = self._parse_ber_progress_count(start_rx_raw)
            start_err = self._parse_ber_progress_count(start_err_raw)
            self._trace_lab(
                progress_query,
                f"{(start_rx_raw or '').strip()} (window {window_index} start)",
                ok=start_rx_raw is not None,
            )
            self._trace_lab(
                error_query,
                f"{(start_err_raw or '').strip()} (window {window_index} start)",
                ok=start_err_raw is not None,
            )

            deadline = time.monotonic() + timeout_s
            # A FAST window can finish before the first query (especially at
            # strong signal), so a complete initial value is valid directly.
            rx_raw = start_rx_raw
            completed_rx = start_rx if start_rx >= completion_bits else 0.0
            end_err = start_err if completed_rx else None
            end_err_raw = start_err_raw if completed_rx else None
            last_progress_raw = start_rx_raw
            last_error_raw = start_err_raw
            while completed_rx < completion_bits and time.monotonic() < deadline:
                await asyncio.sleep(poll_s)
                code, raw_cs = await self.query_callstat()
                if code not in self._connected_callstat_codes():
                    raise RuntimeError(
                        "GSM BER 采样窗中链路离开 Communication: "
                        f"CALLSTAT={code} raw={raw_cs!r}"
                    )
                rx_raw = await self._try_query_many([progress_query])
                last_progress_raw = rx_raw
                rx = self._parse_ber_progress_count(rx_raw)
                if rx < completion_bits:
                    continue
                completed_rx = rx
                end_err_raw = await self._try_query_many([error_query])
                last_error_raw = end_err_raw
                end_err = self._parse_ber_progress_count(end_err_raw)
                break

            if completed_rx < completion_bits:
                self._trace_lab(
                    "# gsm BER window timeout",
                    (
                        f"window={window_index} received={completed_rx:.0f} "
                        f"required={completion_bits} progress_raw={last_progress_raw!r} "
                        f"error_raw={last_error_raw!r}"
                    ),
                    ok=False,
                )
                raise RuntimeError(
                    "GSM BER 采样窗未完成："
                    f"window={window_index}, received={completed_rx:.0f}, "
                    f"required={completion_bits}, "
                    f"{progress_query}={last_progress_raw!r}, "
                    f"{error_query}={last_error_raw!r}"
                )

            ber_raw = await self._try_query_many([ber_query])
            if ber_raw is None:
                raise RuntimeError(f"GSM BER 窗口 {window_index} 查询超时")
            ber = self._parse_ber_value(ber_raw)
            if "999999" in str(ber_raw):
                self._last_bler_abnormal = True
            errors = float(end_err or 0.0)
            use_counts = end_err_raw is not None and completed_rx > 0
            window = {
                "index": window_index,
                "ber": ber,
                "received_bits": int(round(completed_rx)),
                "error_bits": int(round(errors)) if use_counts else None,
                "ber_raw": str(ber_raw).strip(),
                "received_raw": str(rx_raw or "").strip(),
                "error_raw": str(end_err_raw or "").strip() if end_err_raw else None,
                "counter_rolled": False,
                "completed": True,
            }
            windows.append(window)
            errors_label = f"{errors:.0f}" if use_counts else "N/A"
            self._trace_lab(
                ber_query,
                (
                    f"window={window_index}/{window_count} raw={ber_raw!r} "
                    f"ber={ber:.6f} rx={completed_rx:.0f} errors="
                    f"{errors_label}"
                ),
                ok=not self._last_bler_abnormal,
                window=window,
            )

        usable_counts = [
            item
            for item in windows
            if item["error_bits"] is not None and item["received_bits"] > 0
        ]
        total_rx = sum(int(item["received_bits"]) for item in windows)
        if len(usable_counts) == len(windows) and total_rx > 0:
            aggregate = sum(int(item["error_bits"] or 0) for item in windows) / total_rx
            aggregate_mode = "error_bits/received_bits"
        else:
            # 计数不可用时仍使用三完整窗口的中位 BER，避免单个离群读数决定灵敏度。
            ordered = sorted(float(item["ber"]) for item in windows)
            aggregate = ordered[len(ordered) // 2]
            aggregate_mode = "median_ber_fallback"

        self._last_gsm_ber_windows = windows
        self._last_gsm_ber_sample_bits = total_rx
        self._last_bler_raw = "; ".join(
            f"w{item['index']}={item['ber_raw']}" for item in windows
        )
        target = self._lab_trace_target
        self._trace_lab(
            "# gsm BER aggregate",
            (
                f"mode={aggregate_mode} ber={aggregate:.6f} "
                f"windows={len(windows)} received_bits={total_rx}"
            ),
            ok=not self._last_bler_abnormal,
            aggregate_ber=aggregate,
            aggregate_mode=aggregate_mode,
            windows=windows,
            received_bits=total_rx,
            target_ber=target,
            passed=(aggregate < target) if target is not None else None,
        )
        callstat, raw_cs = await self.query_callstat()
        self._last_measure_callstat = callstat
        self._trace_lab(
            "CALLSTAT?",
            f"{(raw_cs or '').strip()} (post-window code={callstat})",
            ok=callstat in self._connected_callstat_codes(),
            parsed_code=callstat,
        )
        return aggregate

    async def _measure_step_bler(self, measurements_per_step: int) -> float:
        mode = str(self._profile.get("sensitivity_mode", "bler")).lower()
        measure_cmds = self._render_profile_commands(
            self._profile.get("bler_measure") or [],
            measurements_per_step=measurements_per_step,
        )
        if mode == "ber":
            measure_cmds = [
                c
                for c in measure_cmds
                if c
                and not re.match(r"^\s*SWP\b", c, re.IGNORECASE)
                and "TPUT" not in c.upper()
            ]
            is_gsm = self._is_gsm_profile()
            if is_gsm and bool(
                self._profile.get("gsm_ber_windowed_sampling", False)
            ):
                return await self._measure_gsm_ber_windows(measurements_per_step)
            # 默认：WCDMA 每点 BER_MEAS OFF→ON；GSM 默认每点不发 CONTS/MEASSTOP。
            restart_each = bool(
                self._profile.get(
                    "ber_restart_each_point", True if not is_gsm else False
                )
            )
            gsm_style = str(
                self._profile.get("ber_point_restart_style", "none")
            ).strip().lower()
            restart_label = "none"
            if is_gsm and gsm_style == "continuous_toggle":
                # 可选：关 Continuous → 开 Continuous（面板对齐旧路径）
                restart = ["MEASSTOP", "CONTS"]
                restart_label = "continuous_toggle"
                await self._try_write_many(restart, label="ber_restart_continuous")
                for cmd in restart:
                    self._trace_lab(cmd, "(write ok)", ok=True)
                settle = max(0.0, float(self._profile.get("ber_point_settle_s", 0.5)))
                if settle > 0:
                    await asyncio.sleep(settle)
                    self._trace_lab(
                        "# after CONTS settle",
                        f"sleep {settle:.1f}s then poll BER? FAST",
                        ok=True,
                    )
            elif restart_each:
                restart = ["CONTS", "BER_MEAS OFF", "BER_MEAS ON"]
                restart_label = "ber_meas_toggle"
                await self._try_write_many(restart, label="ber_restart_continuous")
                for cmd in restart:
                    self._trace_lab(cmd, "(write ok)", ok=True)
            elif is_gsm:
                # 不对 BERRECEIVE? 等窗；OLVL 后由 _measure_point settle + _wait_ber_samples 定时等待，再 BER? FAST。
                restart_label = "settle_only"
                self._trace_lab(
                    "# gsm ber point",
                    "no BERRECEIVE?/MEASSTOP/CONTS; settle then BER? FAST only",
                    ok=True,
                )

            if self._profile.get("ber_poll_during_sample", False):
                bler, text, early_fail = await self._poll_ber_during_sample(
                    measurements_per_step
                )
                self._last_bler_raw = text
                self._last_bler_abnormal = False
                target = self._lab_trace_target
                passed = bler < target if target is not None else None
                self._trace_lab(
                    "# ber point result",
                    (
                        f"early_fail={early_fail} ber={bler:.6f} "
                        f"target={target} pass={passed} "
                        f"restart={restart_label}"
                    ),
                    ok=True,
                    parsed_ber=bler,
                    target_ber=target,
                    passed=passed,
                )
                callstat, raw_cs = await self.query_callstat()
                self._last_measure_callstat = callstat
                self._trace_lab(
                    "CALLSTAT?",
                    f"{(raw_cs or '').strip()} (code={callstat})",
                    ok=True,
                    parsed_code=callstat,
                )
                return bler

            await self._wait_ber_samples(measurements_per_step)
        if measure_cmds:
            await self._try_write_many(measure_cmds, label="bler_measure")
            for cmd in measure_cmds:
                self._trace_lab(cmd, "(write ok)", ok=True)

        queries = self._render_commands(
            "bler_query", measurements_per_step=measurements_per_step
        )
        text = await self._try_query_many(queries)
        self._last_bler_raw = text
        self._last_bler_abnormal = False
        if text is None:
            self._last_bler_abnormal = True
            self._trace_lab(queries[0] if queries else "BER?", "(timeout)", ok=False)
            raise RuntimeError("BLER/BER 查询超时")
        if "999999" in str(text):
            self._last_bler_abnormal = True
        if mode == "ber":
            bler = self._parse_ber_value(text)
            logger.info("MT8821C BER? -> %r (ber=%.6f)", text, bler)
        else:
            bler = self._parse_bler_value(text)
            logger.info("MT8821C TPUT_BLER? -> %r (bler=%.4f)", text, bler)

        target = self._lab_trace_target
        passed = (bler < target) if target is not None else None
        gate = (
            f"target={target} ({(target or 0) * 100:.4g}%) "
            f"ber={bler:.6f} ({bler * 100:.4g}%) "
            f"pass={passed}"
            if target is not None
            else f"ber={bler:.6f}"
        )
        self._trace_lab(
            queries[0] if queries else "BER?",
            f"raw={text!r} | {gate}",
            ok=not self._last_bler_abnormal,
            parsed_ber=bler,
            target_ber=target,
            passed=passed,
        )

        # 链路状态：GSM 每点仅此一次 CALLSTAT?；LTE/WCDMA 仍会在外层复读。
        callstat, raw_cs = await self.query_callstat()
        self._last_measure_callstat = callstat
        self._trace_lab(
            "CALLSTAT?",
            f"{(raw_cs or '').strip()} (code={callstat})",
            ok=True,
            parsed_code=callstat,
        )
        return bler

    @staticmethod
    def _parse_bler_value(text: str) -> float:
        value = MT8821C._parse_first_float(text, default=1.0)
        if value > 1.0:
            return max(0.0, min(1.0, value / 100.0))
        return max(0.0, min(1.0, value))

    def _parse_ber_value(self, text: str) -> float:
        """解析 BER?。

        GSM 手册：BER? type 返回百分比（error/tx×100）；WCDMA 多为比率。
        profile ber_query_is_percent=true 或 GSM profile 时一律按百分比÷100。
        """
        if not text:
            return 1.0
        floats = re.findall(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", str(text))
        if not floats:
            return 1.0
        value = float(floats[-1] if len(floats) >= 2 else floats[0])
        as_percent = bool(self._profile.get("ber_query_is_percent")) or self._is_gsm_profile()
        if as_percent or value > 1.0:
            return max(0.0, min(1.0, value / 100.0))
        return max(0.0, min(1.0, value))

    def _resolve_bler_fallback(self) -> float:
        fallback = self._profile.get("bler_fallback", None)
        if fallback is None:
            raise RuntimeError(
                "MT8821C BLER/吞吐量查询命令未匹配，请检查 sensitivity_mode 或补充实验室 SCPI 命令"
            )
        return float(fallback)

    @staticmethod
    def _throughput_text_to_bler(text: str) -> float:
        value = MT8821C._parse_first_float(text, default=-1.0)
        if value < 0:
            return 1.0
        # TPUT? PER 返回吞吐量百分比（如 95.2），等效 BLER ≈ 1 - PER/100
        if value <= 1.0:
            return max(0.0, min(1.0, 1.0 - value))
        return max(0.0, min(1.0, (100.0 - value) / 100.0))

    @staticmethod
    def _interpolate_sensitivity(
        sweep_data: list[dict],
        target_bler: float,
        stop_power: float,
    ) -> float:
        """按功率从强到弱：在「末个达标点」与「首个超标点」之间线性插值。"""
        if not sweep_data:
            return stop_power

        # 找第一档 BLER > 目标（掉极限后的第一点）
        fail_idx = next(
            (i for i, pt in enumerate(sweep_data) if pt["bler"] > target_bler),
            None,
        )
        if fail_idx is None:
            # 全程达标：真实灵敏度可能低于 stop，返回最弱功率
            return float(sweep_data[-1]["power_dbm"])

        if fail_idx == 0:
            # 起点已超标：达不到 5%，返回起点（并通常伴随校验告警）
            return float(sweep_data[0]["power_dbm"])

        p_good = sweep_data[fail_idx - 1]  # BLER ≤ 目标（较强功率）
        p_fail = sweep_data[fail_idx]  # BLER > 目标（较弱功率）
        denom = p_fail["bler"] - p_good["bler"]
        if abs(denom) < 1e-12:
            return float(p_good["power_dbm"])
        ratio = (target_bler - p_good["bler"]) / denom
        return float(p_good["power_dbm"]) + ratio * (
            float(p_fail["power_dbm"]) - float(p_good["power_dbm"])
        )

    def _render_profile_commands(
        self, raw: list, **kwargs
    ) -> list[str]:
        commands: list[str] = []
        for cmd in raw:
            if not isinstance(cmd, str):
                continue
            try:
                commands.append(cmd.format(**kwargs))
            except Exception:
                commands.append(cmd)
        return commands

    async def _write_profile(self, key: str, **kwargs) -> bool:
        cmds = self._render_commands(key, **kwargs)
        return await self._try_write_many(cmds, label=key)

    def _render_commands(self, key: str, **kwargs) -> list[str]:
        raw = self._profile.get(key) or []
        commands: list[str] = []
        for cmd in raw:
            if not isinstance(cmd, str):
                continue
            try:
                commands.append(cmd.format(**kwargs))
            except Exception:
                commands.append(cmd)
        return commands

    async def _try_write_many(self, commands: list[str], label: str = "") -> bool:
        ok = False
        for cmd in commands:
            try:
                await self.scpi_write(cmd)
                logger.info("MT8821C write ok [%s]: %s", label, cmd)
                ok = True
            except Exception as exc:
                logger.warning("MT8821C write fail [%s]: %s (%s)", label, cmd, exc)
                continue
        return ok

    async def _try_query_many(self, commands: list[str]) -> str | None:
        timeout = float(self._profile.get("per_query_timeout_s", 2.0))
        for cmd in commands:
            try:
                resp = await asyncio.wait_for(self.scpi_query(cmd), timeout=timeout)
                if resp is not None:
                    return str(resp).strip()
            except Exception:
                continue
        return None

    @staticmethod
    def _parse_first_float(text: str, default: float) -> float:
        for token in text.replace(",", " ").split():
            try:
                return float(token)
            except ValueError:
                continue
        return default
