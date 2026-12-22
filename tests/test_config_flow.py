"""Setting up and changing the integration."""

from custom_components.rtb_feed_in.const import (
    CONF_API_TOKEN,
    CONF_ENERGY_ENTITY,
    CONF_HKN,
    CONF_URL,
    DEFAULT_URL,
    DOMAIN,
)
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import TOKENS, Api, Portal


async def test_user_flow_creates_entry(hass: HomeAssistant, portal: Portal) -> None:
    """The default RTB page works; HKN and meter become options."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: DEFAULT_URL, CONF_HKN: True, CONF_ENERGY_ENTITY: "sensor.export"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: DEFAULT_URL}
    assert result["options"] == {CONF_HKN: True, CONF_ENERGY_ENTITY: "sensor.export"}
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is ConfigEntryState.LOADED


async def test_invalid_url(hass: HomeAssistant, portal: Portal) -> None:
    """An address that is no embed page is refused in the form."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: "https://rtb-wildegg.ch/", CONF_HKN: False}
    )
    assert result["errors"] == {CONF_URL: "invalid_url"}


async def test_cannot_connect(hass: HomeAssistant, portal: Portal) -> None:
    """A failing page is reported."""
    portal.fail = True
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: DEFAULT_URL, CONF_HKN: False}
    )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_no_prices_today(hass: HomeAssistant, portal: Portal) -> None:
    """A page without any price (e.g. before the tariff starts) is refused."""
    portal.price = lambda t: None
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: DEFAULT_URL, CONF_HKN: False}
    )
    assert result["errors"] == {"base": "no_prices"}


async def test_options_flow(hass: HomeAssistant, portal: Portal) -> None:
    """HKN and meter can be changed; the meter can be removed."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: DEFAULT_URL, CONF_HKN: False, CONF_ENERGY_ENTITY: "sensor.export"},
    )
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HKN: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options == {CONF_HKN: True, "consumption": False}
    assert entry.state is ConfigEntryState.LOADED


async def test_user_flow_with_token(hass: HomeAssistant, api: Api) -> None:
    """With a token the prices come from the API; the page is not read."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: DEFAULT_URL, CONF_HKN: True, CONF_API_TOKEN: f" {TOKENS[True]} "},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: DEFAULT_URL}
    assert result["options"] == {CONF_HKN: True, CONF_API_TOKEN: TOKENS[True]}
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is ConfigEntryState.LOADED
    assert api.requests[-1]["tariff_type"] == "feed_in"


async def test_token_for_other_hkn_setting(hass: HomeAssistant, api: Api) -> None:
    """The token without HKN does not work for the tariff with HKN."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: DEFAULT_URL, CONF_HKN: True, CONF_API_TOKEN: TOKENS[False]},
    )
    assert result["errors"] == {CONF_API_TOKEN: "invalid_token"}


async def test_api_down(hass: HomeAssistant, api: Api) -> None:
    """A failing API is reported."""
    api.fail = True
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: DEFAULT_URL, CONF_HKN: False, CONF_API_TOKEN: TOKENS[False]},
    )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_options_token(hass: HomeAssistant, portal: Portal, api: Api) -> None:
    """A token is checked against the HKN choice, and can be removed again."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: DEFAULT_URL, CONF_HKN: False}
    )
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HKN: True, CONF_API_TOKEN: TOKENS[False]}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_API_TOKEN: "invalid_token"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HKN: True, CONF_API_TOKEN: TOKENS[True]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_API_TOKEN] == TOKENS[True]
    assert entry.state is ConfigEntryState.LOADED

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HKN: True, CONF_API_TOKEN: ""}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert CONF_API_TOKEN not in entry.options
