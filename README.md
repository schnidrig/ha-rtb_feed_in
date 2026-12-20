# RTB feed-in tariff for Home Assistant

From 1 January 2027, [RTB](https://rtb-wildegg.ch) pays for solar power fed
into its grid at the **quarter-hourly day-ahead spot price** for Switzerland
([RTB.stromproduktion 2027](https://rtb-wildegg.ch/media/files/RTB.stromproduktion%202027.pdf)). The price changes every
15 minutes and can be negative: then feeding in costs money. This integration brings that price into Home Assistant,
and optionally adds up what your feed-in earns each quarter.

Unofficial: not made or supported by RTB. The prices come from RTB's public price chart on
[dynamische-stromtarife.ch](https://portal.dynamische-stromtarife.ch). Other energy providers on that portal work too,
with their own chart page.

## What you get

| Sensor | |
|---|---|
| **Feed-in price** | What a kWh fed in earns in the current 15 minutes, in CHF/kWh, excluding VAT |
| **Feed-in compensation this quarter** | CHF earned since the start of the quarter (only if you choose a feed-in meter) |
| **Consumption price** | What a kWh from the grid costs now, in CHF/kWh incl. VAT (optional, see below) |

The price sensor's `prices` attribute lists every 15-minute slot of today and, from about 17:00, tomorrow
(`start`, `end`, `price`); `tomorrow_available` says whether tomorrow is complete. `min_today`, `max_today` and
`average_today` help in automations, for example to charge a battery instead of feeding in when the price is negative.

The compensation sensor prices each increase of your feed-in meter at the slot it happened in, and starts at zero
each quarter, as RTB pays out quarterly. Attributes: `energy` (kWh fed in this quarter), `average_price`, and
`unpriced_energy` (fed in while no price was known yet; it is priced as soon as the price is published).

Not included: the quarterly **minimum remuneration premium** (*Minimalvergütungsprämie*). For systems up to 150 kWp,
RTB adds it after the quarter if the BFE reference market price was below the legal minimum (6 Rp./kWh up to
30 kWp). See the tariff sheet above.

## Consumption price

Optionally, the integration also tells what a kWh **drawn** from the grid costs. Turn on *Consumption price* under
**Configure** and choose your tariffs (households: *RTB.basisstrom* and *RTB.netznutzung D*), your municipality and
the VAT rate. The **Consumption price** sensor (CHF/kWh) adds up:

- the energy tariff and the grid tariff for the current time (high or low tariff, summer or winter),
- the municipality's concession levy (Niederlenz: 0.50 Rp./kWh),
- VAT (8.1%).

The prices come from RTB's tariff file (`…_tariffs.json`, linked from its electricity pages); the integration checks
for new files every 6 hours and switches to the next year's tariffs by itself. The attributes show the parts
(`energy`, `grid`, `levy`, `vat_rate`), the tariffs used, `valid_until`, and today's and tomorrow's 15-minute
prices in `prices`.

For 2027 the sum equals RTB's tariff sheet (*RTB.basisstrom / RTB.netznutzung D 2027*) exactly. RTB's **2026** file
leaves out the federal levies (Swissgrid system services, grid surcharge, electricity reserve, solidarised costs:
3.03 Rp./kWh), so until 31 December 2026 the sensor is 3.27 Rp./kWh (with VAT) too low. Monthly fees (basic fee,
metering) are not part of a price per kWh and are not included.

**Energy dashboard:** Settings → Dashboards → Energy → Electricity grid → your grid connection → *Cost tracking* →
*Use an entity with current price* → **Consumption price**.

## Install

**HACS:** HACS → ⋮ → Custom repositories → `https://github.com/schnidrig/ha-rtb_feed_in`, type *Integration*.
Install **RTB Feed-in Tariff** and restart Home Assistant.

**Manually:** copy `custom_components/rtb_feed_in` into the `custom_components` folder of your configuration and
restart.

## Set up

Settings → Devices & services → Add integration → **RTB Feed-in Tariff**.

- **Price page**: keep the default for RTB.
- **HKN assigned to RTB**: switch on if your system is certified by Pronovo and its guarantees of origin go to RTB
  (standing order). RTB then pays 2 Rp./kWh more in 2027, and the price includes it.
- **Feed-in energy meter** (optional): a sensor with the total energy fed into the grid (kWh, Wh or MWh), for
  example from your inverter or smart meter. It adds the compensation sensor.

HKN and meter can be changed later under **Configure**.

**Energy dashboard:** Settings → Dashboards → Energy → Electricity grid → your return to grid → *Use an entity with
current price* → **Feed-in price**. Home Assistant then computes the compensation itself, by day, week and month.

## Price chart

With the [ApexCharts card](https://github.com/RomRider/apexcharts-card):

```yaml
type: custom:apexcharts-card
header:
  show: true
  title: Feed-in price
  show_states: true
graph_span: 2d
span:
  start: day
now:
  show: true
series:
  - entity: sensor.rtb_feed_in_tariff_feed_in_price
    name: Price
    curve: stepline
    float_precision: 4
    data_generator: |
      return entity.attributes.prices.map((p) => [new Date(p.start).getTime(), p.price]);
```

## How it fetches

One request per day after 17:00, when tomorrow's prices appear; until they are complete it tries every 15 minutes.
The price page is a web page, not an API: if its layout changes, the integration logs an error and the price sensor
becomes unknown until it is updated.

## Development

```bash
uv venv --python 3.14 && uv pip install -r requirements_dev.txt
.venv/bin/pytest
.venv/bin/ruff check .
```

## License

GNU General Public License v3.0, see [LICENSE](LICENSE).
