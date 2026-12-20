"""Constants for the rtb_feed_in integration."""

from datetime import time, timedelta

DOMAIN = "rtb_feed_in"

# RTB's public price page on dynamische-stromtarife.ch. Other energy providers
# on the same portal have their own embed page; its address can be set up instead.
DEFAULT_URL = (
    "https://portal.dynamische-stromtarife.ch/embed/"
    "RzzlqZ8MSFsxQ8m5nEN8zbIg7NlAv-352pHfZTa3Kws"
)

CONF_URL = "url"
CONF_HKN = "hkn"
CONF_ENERGY_ENTITY = "energy_entity"

TIME_ZONE = "Europe/Zurich"
SLOT = timedelta(minutes=15)
# Tomorrow's prices are published from 17:00 Swiss time.
PUBLISH = time(17, 0, 30)
# How often to try again while tomorrow's prices are missing after PUBLISH,
# and after a failed request.
RETRY = timedelta(minutes=15)
# Prices kept for settling energy fed in earlier (e.g. after an outage).
KEEP = timedelta(days=2)

# Consumption price: RTB's tariff files, linked from its electricity pages.
TARIFF_PAGE = "https://rtb-wildegg.ch/de/services/moerikenwildegg/elektrizitaet"
TARIFF_REFRESH = timedelta(hours=6)
CONF_CONSUMPTION = "consumption"
CONF_ENERGY_TARIFF = "energy_tariff"
CONF_GRID_TARIFF = "grid_tariff"
CONF_MUNICIPALITY = "municipality"
CONF_VAT = "vat_rate"
DEFAULT_ENERGY_TARIFF = "RTB.basisstrom"
DEFAULT_GRID_TARIFF = "RTB.netznutzung D"
DEFAULT_VAT = 8.1
