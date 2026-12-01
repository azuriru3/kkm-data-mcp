"""MCP server for Ministry of Health Malaysia (KKM) open data."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import data as d

mcp = MCPServer(
    name="kkm-data",
    title="KKM open data (Ministry of Health Malaysia)",
    instructions=(
        "Tools for open data published by the Ministry of Health Malaysia (KKM): "
        "blood donations since 2006, new blood donors by age, organ donation pledges since 2009, "
        "the registry of about 5,000 public health facilities with locations, and hospital bed, ICU "
        "and ventilator utilisation. Dates are YYYY, YYYY-MM or YYYY-MM-DD. State names can be written "
        "freely (for example 'KL', 'W.P. Kuala Lumpur', 'Penang'). Always tell the user the date range "
        "and the latest data date that a tool returns, and say that private facilities are not in the registry."
    ),
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except d.DataError as e:
        raise ToolError(str(e)) from None
    except OSError as e:
        raise ToolError(f"Could not download KKM data from GitHub: {e}. Try again shortly.") from None


@mcp.tool(annotations=READ_ONLY)
def blood_donations(
    state: str | None = None,
    hospital: str | None = None,
    start: str | None = None,
    end: str | None = None,
    period: str = "month",
) -> dict:
    """Blood donations in Malaysia, by state or by blood bank hospital, summed per day, month or year.

    Gives totals plus breakdowns by blood group (A, B, O, AB), centre vs mobile drive,
    whole blood vs apheresis, donor group (civilian, student, police and army) and
    first-time, regular and irregular donors. Daily data since 2006.

    Args:
        state: State name, or "Malaysia" (default) for the national total. Ignored if hospital is given.
        hospital: Blood bank hospital, for example "Pusat Darah Negara" or "Hospital Sultanah Aminah". Part of the name is enough.
        start: First date. Defaults to the last 30 days (day), 12 months (month) or all years (year).
        end: Last date. Defaults to the latest data.
        period: "day", "month" or "year".
    """
    return _run(d.blood_donations, d.rows("donations_state"), d.rows("donations_facility"),
                state=state, hospital=hospital, start=start, end=end, period=period)


@mcp.tool(annotations=READ_ONLY)
def new_blood_donors_by_age(
    state: str | None = None,
    hospital: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict:
    """First-time blood donors by age group (17-24 up to 60-64) for a state, hospital or all of Malaysia.

    Args:
        state: State name, or "Malaysia" (default). Ignored if hospital is given.
        hospital: Blood bank hospital. Part of the name is enough.
        start: First date. Defaults to 12 months before the latest data.
        end: Last date. Defaults to the latest data.
    """
    return _run(d.new_donors_by_age, d.rows("newdonors_state"), d.rows("newdonors_facility"),
                state=state, hospital=hospital, start=start, end=end)


@mcp.tool(annotations=READ_ONLY)
def organ_pledges(
    state: str | None = None,
    start: str | None = None,
    end: str | None = None,
    period: str = "year",
) -> dict:
    """Organ donation pledges in Malaysia by state, summed per day, month or year. Data since 2009.

    Args:
        state: State name, or "Malaysia" (default).
        start: First date. Defaults to the last 30 days (day), 12 months (month) or all years (year).
        end: Last date. Defaults to the latest data.
        period: "day", "month" or "year".
    """
    return _run(d.organ_pledges, d.rows("pledges_state"), state=state, start=start, end=end, period=period)


@mcp.tool(annotations=READ_ONLY)
def search_facilities(
    query: str | None = None,
    state: str | None = None,
    district: str | None = None,
    category: str | None = None,
    limit: int = 20,
) -> dict:
    """Search the KKM registry of public health facilities: hospitals, klinik kesihatan, dental clinics, health offices and labs.

    Returns name, KKM facility code, type, address, phone, email and coordinates.
    Private clinics and hospitals are not in this registry.

    Args:
        query: Words to find in the name, address, town, postcode or facility type, for example "klinik kesihatan seksyen 7" or "40150".
        state: State name, for example "Selangor" or "KL".
        district: District, for example "Petaling".
        category: "hospital", "clinic", "dental clinic", "health office", "lab", or a KKM category such as "KLINIK".
        limit: Maximum results (1 to 100).
    """
    return _run(d.search_facilities, d.rows("facilities"), query=query, state=state,
                district=district, category=category, limit=limit)


@mcp.tool(annotations=READ_ONLY)
def nearest_facilities(
    latitude: float,
    longitude: float,
    category: str | None = None,
    limit: int = 5,
) -> dict:
    """Public health facilities nearest to a point in Malaysia, by straight-line distance.

    Args:
        latitude: Decimal degrees, for example 3.139.
        longitude: Decimal degrees, for example 101.687.
        category: Optional filter: "hospital", "clinic", "dental clinic" and so on.
        limit: Number of facilities (1 to 50).
    """
    return _run(d.nearest_facilities, d.rows("facilities"), latitude, longitude, category=category, limit=limit)


@mcp.tool(annotations=READ_ONLY)
def get_facility(code: str) -> dict:
    """Full record of one public health facility by its KKM facility code, for example "11-01030012"."""
    return _run(d.get_facility, d.rows("facilities"), code)


@mcp.tool(annotations=READ_ONLY)
def facility_counts(state: str | None = None) -> dict:
    """Number of public health facilities by category and by state, for Malaysia or one state."""
    return _run(d.facility_summary, d.rows("facilities"), state=state)


@mcp.tool(annotations=READ_ONLY)
def bed_utilisation(state: str | None = None, hospital: str | None = None) -> dict:
    """Hospital bed, ICU bed and ventilator counts and utilisation (% in use) from KKM's latest published snapshot.

    With no arguments, returns every state and the Malaysia total. With a state, returns
    the state total and each reporting hospital in it.

    Args:
        state: State name.
        hospital: Hospital name. Part of the name is enough.
    """
    as_of = None
    try:
        as_of = d.kkmnow_metadata().get("bed_util", {}).get("table_state")
    except OSError:
        pass
    return _run(d.bed_utilisation, d.rows("bedutil_state"), d.rows("bedutil_facility"),
                state=state, hospital=hospital, as_of=as_of)


@mcp.tool(annotations=READ_ONLY)
def data_freshness() -> dict:
    """When each KKM dataset was last updated, and where it comes from."""
    def latest(name):
        return max(r["date"] for r in d.rows(name))

    def run():
        meta = d.kkmnow_metadata()
        return {
            "blood_donations": {"latest_data": latest("donations_state"), "source": "github.com/MoH-Malaysia/data-darah-public"},
            "organ_pledges": {"latest_data": latest("pledges_state"), "source": "github.com/MoH-Malaysia/data-organ-public"},
            "facilities": {"as_of": "2025-12-31", "source": "github.com/MoH-Malaysia/data-resources-public"},
            "bed_utilisation": {"as_of": meta.get("bed_util", {}).get("table_state"), "source": "github.com/MoH-Malaysia/data-resources-public"},
            "licence": "Data published openly by the Ministry of Health Malaysia. This server is not affiliated with KKM.",
        }

    return _run(run)


def main() -> None:
    mcp.run()
