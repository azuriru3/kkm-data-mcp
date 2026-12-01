import pytest

from kkm_data_mcp import data as d


def blood(date, place, n, key="state"):
    row = {f: "0" for f in d.BLOOD_FIELDS}
    row.update({"date": date, key: place, "daily": str(n), "blood_o": str(n)})
    return row


STATE = [
    blood("2025-01-01", "Malaysia", 10), blood("2025-01-02", "Malaysia", 5),
    blood("2025-02-01", "Malaysia", 7), blood("2025-02-01", "W.P. Kuala Lumpur", 3),
]
FAC = [blood("2025-02-01", "Pusat Darah Negara", 3, "hospital"), blood("2025-02-01", "Hospital Sultanah Aminah", 4, "hospital")]


def test_norm_state_variants():
    for s in ["W.P. Kuala Lumpur", "Wp Kuala Lumpur", "WILAYAH PERSEKUTUAN KUALA LUMPUR", "KL", "kuala lumpur"]:
        assert d.norm_state(s) == "wp kuala lumpur"
    assert d.norm_state("Penang") == "pulau pinang"
    assert d.norm_state("putrajaya") == "wp putrajaya"


def test_blood_monthly_totals():
    out = d.blood_donations(STATE, FAC, start="2025-01", end="2025-02", period="month")
    assert [r["period"] for r in out["rows"]] == ["2025-01", "2025-02"]
    assert out["rows"][0]["donations"] == 15 and out["rows"][0]["days"] == 2
    assert out["total"]["donations"] == 22 and out["total"]["blood_o"] == 22


def test_blood_by_state_alias():
    out = d.blood_donations(STATE, FAC, state="KL", start="2025", period="year")
    assert out["place"] == "W.P. Kuala Lumpur" and out["total"]["donations"] == 3


def test_blood_hospital_partial_name():
    out = d.blood_donations(STATE, FAC, hospital="aminah", start="2025", period="year")
    assert out["place"] == "Hospital Sultanah Aminah" and out["total"]["donations"] == 4


def test_ambiguous_and_unknown_names():
    with pytest.raises(d.DataError, match="several"):
        d.pick_name("a", ["Pusat Darah Negara", "Hospital Sultanah Aminah"], "hospital")
    with pytest.raises(d.DataError, match="Unknown state"):
        d.blood_donations(STATE, FAC, state="Atlantis")


def test_default_window_is_last_12_months():
    out = d.blood_donations(STATE, FAC)
    assert out["from"] == "2024-03-01" and out["to"] == "2025-02-01"


def test_bad_dates():
    with pytest.raises(d.DataError):
        d.blood_donations(STATE, FAC, start="March 2025")
    with pytest.raises(d.DataError, match="after"):
        d.blood_donations(STATE, FAC, start="2025-03", end="2025-01")


def test_end_of_month_and_year():
    assert str(d.end_of("2024-02", "end")) == "2024-02-29"
    assert str(d.end_of("2025", "end")) == "2025-12-31"


def test_organ_pledges_merge_spellings():
    rows = [
        {"date": "2022-09-01", "state": "W.P. Kuala Lumpur", "daily": "2"},
        {"date": "2022-09-10", "state": "Wp Kuala Lumpur", "daily": "3"},
    ]
    out = d.organ_pledges(rows, state="kl", start="2022", period="year")
    assert out["total_pledges"] == 5 and out["place"] == "W.P. Kuala Lumpur"


def fac(code, name, cat, state, lat, lon, district="PETALING"):
    return {
        "KOD_FASILITI": code, "NAMA": name, "KATEGORI_FASILITI": cat, "JENIS_FASILITI": "KLINIK KESIHATAN",
        "SUBSEKTOR": "KKM", "NEGERI": state, "DAERAH": district, "DAERAH_PENTADBIRAN": "", "ALAMAT": "Jalan 1",
        "BANDAR": "", "POSKOD": "40000", "TELEFON": "", "EMEL": "", "LATITUD": str(lat), "LONGITUD": str(lon),
    }


FACS = [
    fac("A1", "KLINIK KESIHATAN SEKSYEN 7", "KLINIK", "SELANGOR", 3.07, 101.49),
    fac("A2", "HOSPITAL SHAH ALAM", "HOSPITAL", "SELANGOR", 3.07, 101.49 + 0.05),
    fac("B1", "HOSPITAL KUALA LUMPUR", "HOSPITAL", "WILAYAH PERSEKUTUAN KUALA LUMPUR", 3.17, 101.70, "KUALA LUMPUR"),
    fac("B2", "JKWPKL & PUTRAJAYA", "JABATAN KESIHATAN NEGERI", "WILAYAH PERSEKUTUAN KUALA LUMPUR DAN PUTRAJAYA", 3.1, 101.7, "KUALA LUMPUR"),
]


def test_search_facilities():
    out = d.search_facilities(FACS, query="seksyen 7")
    assert out["matches"] == 1 and out["facilities"][0]["code"] == "A1"
    assert d.search_facilities(FACS, category="hospital")["matches"] == 2
    assert d.search_facilities(FACS, state="KL")["matches"] == 2  # includes the joint KL/Putrajaya office


def test_nearest_facilities_order_and_distance():
    out = d.nearest_facilities(FACS, 3.07, 101.49, category="hospital", limit=1)
    f = out["facilities"][0]
    assert f["code"] == "A2" and 5 < f["distance_km"] < 6
    with pytest.raises(d.DataError, match="outside Malaysia"):
        d.nearest_facilities(FACS, 51.5, -0.1)


def test_get_facility_and_counts():
    assert d.get_facility(FACS, "b1")["name"] == "HOSPITAL KUALA LUMPUR"
    assert d.facility_summary(FACS, state="Selangor")["by_category"] == {"KLINIK": 1, "HOSPITAL": 1}


def test_bed_utilisation_state_includes_hospitals():
    st = [{"state": "Selangor", "beds_nonicu": "100", "util_nonicu": "50.04", "beds_icu": "", "util_icu": "", "vent": "", "util_vent": ""}]
    hs = [{"hospital": "Hospital Shah Alam", "state": "Selangor", "beds_nonicu": "40", "util_nonicu": "60", "beds_icu": "", "util_icu": "", "vent": "", "util_vent": ""},
          {"hospital": "Hospital X", "state": "Selangor", "beds_nonicu": "", "util_nonicu": "", "beds_icu": "", "util_icu": "", "vent": "", "util_vent": ""}]
    out = d.bed_utilisation(st, hs, state="selangor", as_of="2024-09-06 23:59")
    assert out["rows"][0] == {"state": "Selangor", "non_icu_beds": 100, "non_icu_utilisation_pct": 50.0}
    assert len(out["rows"]) == 2


@pytest.mark.live
def test_live_data_loads():
    out = d.blood_donations(d.rows("donations_state"), d.rows("donations_facility"))
    assert out["total"]["donations"] > 10000
    assert d.facility_summary(d.rows("facilities"))["total"] > 4000
