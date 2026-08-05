"""Band configuration registry — all LTE and NR bands with channel/frequency data."""

from dataclasses import dataclass


@dataclass
class BandConfig:
    name: str
    dl_freq_mhz: float
    ul_freq_mhz: float
    dl_earfcn: int
    ul_earfcn: int
    bandwidth_mhz: float
    duplex: str
    technology: str  # "LTE" or "NR"


# LTE Bands (FDD)
LTE_BANDS = [
    BandConfig("B1",  2110.0, 1920.0,   100, 18000,  20.0, "FDD", "LTE"),
    BandConfig("B2",  1930.0, 1850.0,   900, 18700,  20.0, "FDD", "LTE"),
    BandConfig("B3",  1805.0, 1710.0,  1575, 19575,  20.0, "FDD", "LTE"),
    BandConfig("B4",  2110.0, 1710.0,  2175, 20175,  20.0, "FDD", "LTE"),
    BandConfig("B5",   869.0,  824.0,  2525, 20525,  10.0, "FDD", "LTE"),
    BandConfig("B7",  2620.0, 2500.0,  3100, 21100,  20.0, "FDD", "LTE"),
    BandConfig("B8",   925.0,  880.0,  3625, 21625,  10.0, "FDD", "LTE"),
    BandConfig("B12",  729.0,  699.0,  5095, 23130,  10.0, "FDD", "LTE"),
    BandConfig("B13",  746.0,  777.0,  5230, 23280,  10.0, "FDD", "LTE"),
    BandConfig("B17",  734.0,  704.0,  5750, 23800,  10.0, "FDD", "LTE"),
    BandConfig("B18",  867.5,  822.5,  5925, 24075,   5.0, "FDD", "LTE"),
    BandConfig("B19",  882.5,  837.5,  6075, 24225,   5.0, "FDD", "LTE"),
    BandConfig("B20",  791.0,  832.0,  6300, 24300,  20.0, "FDD", "LTE"),
    BandConfig("B25", 1930.0, 1850.0,  8365, 26365,  20.0, "FDD", "LTE"),
    BandConfig("B26",  859.0,  814.0,  8865, 26865,  15.0, "FDD", "LTE"),
    BandConfig("B28",  758.0,  703.0,  9435, 27585,  20.0, "FDD", "LTE"),
    BandConfig("B66", 2110.0, 1710.0, 66886, 132622, 20.0, "FDD", "LTE"),
    BandConfig("B71",  634.4,  680.4,  68760, 133296,  5.0, "FDD", "LTE"),
]

# LTE Bands (TDD)
LTE_TDD_BANDS = [
    BandConfig("B38", 2595.0, 2595.0, 38000, 38000, 20.0, "TDD", "LTE"),
    BandConfig("B40", 2350.0, 2350.0, 39150, 39150, 20.0, "TDD", "LTE"),
    BandConfig("B41", 2535.0, 2535.0, 40340, 40340, 20.0, "TDD", "LTE"),
    BandConfig("B42", 3500.0, 3500.0, 42590, 42590, 10.0, "TDD", "LTE"),
    BandConfig("B48", 3625.0, 3625.0, 55990, 55990, 10.0, "TDD", "LTE"),
]

# NR Bands (FDD)
NR_FDD_BANDS = [
    BandConfig("N1",  2110.0, 1920.0, 422000, 384000, 20.0, "FDD", "NR"),
    BandConfig("N2",  1930.0, 1850.0, 386000, 370000, 20.0, "FDD", "NR"),
    BandConfig("N3",  1805.0, 1710.0, 361000, 342000, 20.0, "FDD", "NR"),
    BandConfig("N5",   869.0,  824.0, 173800, 164800, 20.0, "FDD", "NR"),
    BandConfig("N7",  2620.0, 2500.0, 524000, 500000, 20.0, "FDD", "NR"),
    BandConfig("N8",   925.0,  880.0, 185000, 176000, 20.0, "FDD", "NR"),
    BandConfig("N12",  729.0,  699.0, 145800, 139800, 15.0, "FDD", "NR"),
    BandConfig("N20",  791.0,  832.0, 158200, 166400, 20.0, "FDD", "NR"),
    BandConfig("N25", 1930.0, 1850.0, 386000, 370000, 20.0, "FDD", "NR"),
    BandConfig("N26",  859.0,  814.0, 171800, 162800, 15.0, "FDD", "NR"),
    BandConfig("N28",  758.0,  703.0, 151600, 140600, 20.0, "FDD", "NR"),
    BandConfig("N66", 2110.0, 1710.0, 422000, 342000, 20.0, "FDD", "NR"),
]

# NR Bands (TDD)
NR_TDD_BANDS = [
    BandConfig("N38", 2595.0, 2595.0, 519000, 519000, 40.0, "TDD", "NR"),
    BandConfig("N40", 2350.0, 2350.0, 470000, 470000, 40.0, "TDD", "NR"),
    BandConfig("N41", 2535.0, 2535.0, 507000, 507000, 100.0, "TDD", "NR"),
    BandConfig("N77", 3550.0, 3550.0, 650000, 650000, 100.0, "TDD", "NR"),
    BandConfig("N78", 3450.0, 3450.0, 650000, 650000, 100.0, "TDD", "NR"),
    BandConfig("N79", 4750.0, 4750.0, 730000, 730000, 100.0, "TDD", "NR"),
]

# GSM：dl_earfcn/ul_earfcn 存默认 ARFCN（GSM UL=DL 同号）
GSM_BANDS = [
    BandConfig("GSM850", 869.2, 824.2, 128, 128, 0.2, "FDD", "GSM"),
    BandConfig("GSM900", 947.4, 902.4, 62, 62, 0.2, "FDD", "GSM"),
    BandConfig("E-GSM", 947.4, 902.4, 62, 62, 0.2, "FDD", "GSM"),
    BandConfig("P-GSM", 947.4, 902.4, 62, 62, 0.2, "FDD", "GSM"),
    BandConfig("R-GSM", 947.4, 902.4, 62, 62, 0.2, "FDD", "GSM"),
    BandConfig("DCS1800", 1842.8, 1747.8, 698, 698, 0.2, "FDD", "GSM"),
    BandConfig("GSM1800", 1842.8, 1747.8, 698, 698, 0.2, "FDD", "GSM"),
    BandConfig("PCS1900", 1960.0, 1880.0, 661, 661, 0.2, "FDD", "GSM"),
    BandConfig("GSM1900", 1960.0, 1880.0, 661, 661, 0.2, "FDD", "GSM"),
]

ALL_BANDS: dict[str, BandConfig] = {}
for b in LTE_BANDS + LTE_TDD_BANDS + NR_FDD_BANDS + NR_TDD_BANDS + GSM_BANDS:
    ALL_BANDS[b.name] = b


def get_band(name: str) -> BandConfig:
    if name not in ALL_BANDS:
        raise ValueError(f"Unknown band: {name}")
    return ALL_BANDS[name]


def get_bands_by_technology(tech: str) -> list[BandConfig]:
    return [b for b in ALL_BANDS.values() if b.technology == tech]
