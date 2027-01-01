"""Tests hors ligne : réponses EEX simulées au format réel (header / data). Lancer : python -m pytest"""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import archive  # noqa: E402
import rapport_settlements as rs  # noqa: E402

HEADER = ["shortCode", "maturityDate", "tradeDate", "totVolTrdd", "grossOpenInt",
          "grossOpenIntSz", "netOpenInt", "netOpenIntSz", "settlPx"]
TODAY = date(2026, 10, 14)
SESSION = date(2026, 10, 13)
SEANCES = ["2026-09-30", "2026-10-01", "2026-10-12", "2026-10-13"]


class Resp:
    def __init__(self, body, status=200):
        self.status_code, self.ok, self._body, self.text, self.headers = status, status < 400, body, str(body), {}

    def json(self):
        return self._body


def fake_get(missing=(), wrong_contract=False, calls=None, seances=SEANCES):
    def get(url, params, headers, timeout):
        code, mat = params["shortCode"], int(params["maturity"])
        if calls is not None:
            calls.append((code, mat))
        base = 2.0 if params["commodity"] == "GO" else 150.0
        dates = seances[:-1] if (code, mat) in missing else seances
        rows = [[code, mat, d, None, 0, 0, None, None, base + i / 10] for i, d in enumerate(dates)]
        if wrong_contract:
            rows[0][1] = mat + 1
        return Resp({"header": HEADER, "data": rows, "currency": "EUR", "uOM": "MWh"})
    return get


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(rs, "PAUSE", 0)


N_GAZ = rs.GAS_MONTHS + rs.GAS_YEARS                       # contrats par marché gazier
N_TOTAL = 1 + rs.POWER_YEARS + 2 * N_GAZ + 3 * rs.GO_MATURITIES  # power + TTF/PEG + GO


def test_contrats_suivis():
    cs = rs.contracts_for(SESSION)
    assert len(cs) == N_TOTAL
    assert len({c for c in cs}) == len(cs)                   # aucun contrat en double
    egos = {(c.maturity, c.contrat) for c in cs if c.short_code == "EGOS"}
    assert egos == {("202701", "Prod. 2026"), ("202801", "Prod. 2027"), ("202901", "Prod. 2028")}
    p = next(c for c in cs if c.short_code == "EGOE").params(date(2026, 10, 12), date(2026, 10, 16))
    assert (p["product"], p["area"], p["maturityType"], p["maturity"]) == ("Renewable Power", "EU", "Month", "202701")


@pytest.mark.parametrize("session, cotee", [
    (date(2027, 1, 1), True),
    (date(2027, 1, 15), True),
    (date(2027, 1, 27), True),    # dernier jour de négociation
    (date(2027, 1, 28), False),
])
def test_go_echeance_de_janvier_en_cours(session, cotee):
    go = [c for c in rs.contracts_for(session) if c.commodity == "GO"]
    attendues = [("202801", "Prod. 2027", "janv. 2028"), ("202901", "Prod. 2028", "janv. 2029"),
                 ("203001", "Prod. 2029", "janv. 2030")]
    if cotee:
        attendues.insert(0, ("202701", "Prod. 2026", "janv. 2027"))
    for code in ("EGOS", "EGOE", "EGOH"):
        assert [(c.maturity, c.contrat, c.echeance) for c in go if c.short_code == code] == attendues


@pytest.mark.parametrize("year, jour", [
    (2027, date(2027, 1, 27)),    # le 31 est un dimanche
    (2028, date(2028, 1, 27)),    # le 31 est un lundi
    (2030, date(2030, 1, 29)),    # le 31 est un jeudi
])
def test_go_dernier_jour_de_negociation(year, jour):
    assert rs.go_last_trading_day(year) == jour


def test_go_echeance_en_cours_stockee_jusqu_au_dernier_jour(monkeypatch):
    monkeypatch.setattr(rs.requests, "get", fake_get(seances=["2027-01-26", "2027-01-27", "2027-01-28"]))
    history, fetched = rs.fetch_window(date(2027, 1, 29))
    stored = {r["session"] for r in history if r["short_code"] == "EGOS" and r["maturity"] == "202701"}
    assert stored == {date(2027, 1, 26), date(2027, 1, 27)}
    rows, errors = rs.report_rows(date(2027, 1, 27), fetched)
    last = next(r for r in rows if r["short_code"] == "EGOS" and r["maturity"] == "202701")
    assert errors == [] and (last["settlement"], last["prix_prec"]) == (2.1, 2.0)
    rows, errors = rs.report_rows(date(2027, 1, 28), fetched)
    assert errors == [] and not [r for r in rows if r["commodity"] == "GO" and r["maturity"] == "202701"]


def test_historique_complet_en_un_lancement(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(rs.requests, "get", fake_get(calls=calls))
    history, fetched = rs.fetch_window(TODAY)
    assert len(calls) == len(set(calls))                         # une requête par contrat
    path, added, total = archive.upsert(history, tmp_path / "settlements.csv")
    df = archive.load_settlements(path=path)
    assert set(df["session"]) == {date.fromisoformat(d) for d in SEANCES}
    # Month-Ahead : celui du mois suivant chaque séance
    ma = df[df["contrat"] == "Month-Ahead"]
    assert set(ma.loc[ma["session"] == date(2026, 9, 30), "maturity"]) == {"202610"}
    assert set(ma.loc[ma["session"] == SESSION, "maturity"]) == {"202611"}
    assert len(df[df["session"] == SESSION]) == N_TOTAL and added == total == len(df)


def test_relance_sans_doublon_et_historique_conserve(monkeypatch, tmp_path):
    monkeypatch.setattr(rs.requests, "get", fake_get())
    f = tmp_path / "settlements.csv"
    old_row = {**rs.contracts_for(date(2026, 6, 1))[0].__dict__, "session": date(2026, 6, 1),
               "settlement": 90.0, "devise": "EUR", "unite": "MWh"}
    archive.upsert([old_row], f)                                  # séance ancienne déjà stockée
    history, _ = rs.fetch_window(TODAY)
    _, added1, total1 = archive.upsert(history, f)
    _, added2, total2 = archive.upsert(history, f)                # même lancement rejoué
    assert added2 == 0 and total2 == total1 == len(history) + 1
    assert archive.load_settlements(end="2026-06-30", path=f)["settlement"].tolist() == [90.0]


def test_mail_et_donnees_manquantes(monkeypatch):
    monkeypatch.setattr(rs.requests, "get", fake_get(missing={("EGOH", 202901)}))
    _, fetched = rs.fetch_window(TODAY)
    rows, errors = rs.report_rows(SESSION, fetched)
    assert len(errors) == 1 and "GO Hydraulique (EU) Prod. 2028" in errors[0] and "12/10/2026" in errors[0]
    egos = next(r for r in rows if r["short_code"] == "EGOS" and r["maturity"] == "202701")
    assert (egos["settlement"], egos["prix_prec"]) == (2.3, 2.2)
    subject, html, _ = rs.build_report(rows, errors, SESSION)
    assert subject.startswith("[INCOMPLET]") and "Garanties d'origine" in html and "EUR/MWh" in html


def test_reponse_d_un_autre_contrat_signalee(monkeypatch):
    monkeypatch.setattr(rs.requests, "get", fake_get(wrong_contract=True))
    history, fetched = rs.fetch_window(TODAY)
    rows, errors = rs.report_rows(SESSION, fetched)
    assert history == [] and all("autre contrat" in e for e in errors)


def test_colonnes_absentes_signalees():
    with pytest.raises(rs.DataNotFoundError, match="colonnes absentes"):
        rs.parse_history({"header": ["shortCode", "tradeDate"], "data": []}, rs.contracts_for(SESSION)[0])


def test_historique_refuse_les_valeurs_manquantes(tmp_path):
    row = {c: "x" for c in archive.COLUMNS} | {"session": SESSION, "settlement": None}
    with pytest.raises(ValueError):
        archive.upsert([row], tmp_path / "settlements.csv")


def test_courbe_gaz_glissante():
    ttf = [c for c in rs.contracts_for(SESSION) if c.marche == "Gaz TTF"]
    mois = [(c.contrat, c.maturity) for c in ttf if c.maturity_type == "Month"]
    assert mois == [("Month-Ahead", "202611"), ("M+2", "202612"), ("M+3", "202701"),
                    ("M+4", "202702"), ("M+5", "202703"), ("M+6", "202704")]
    cals = [(c.contrat, c.maturity) for c in ttf if c.maturity_type == "Year"]
    assert cals == [("Cal-27", "202701"), ("Cal-28", "202801"), ("Cal-29", "202901")]
    assert all(c.short_code == "G3BM" for c in ttf if c.maturity_type == "Month")
    # Passage d'année : la séance de décembre 2026 a M+1 = janvier 2027
    dec = [c for c in rs.contracts_for(date(2026, 12, 15)) if c.marche == "Gaz PEG"]
    assert dec[0].maturity == "202701" and dec[0].short_code == "G5BM"


@pytest.mark.parametrize(("session", "cals"), [
    (date(2026, 12, 15), [("Cal-27", "202701"), ("Cal-28", "202801")]),
    (date(2027, 1, 4), [("Cal-28", "202801"), ("Cal-29", "202901")]),
])
def test_cal_power_glissants(session, cals):
    power = [c for c in rs.contracts_for(session) if c.marche == "Power Base France"]
    assert [(c.contrat, c.maturity) for c in power if c.maturity_type == "Year"] == cals
    assert all(c.short_code == "F7BY" and c.in_report for c in power if c.maturity_type == "Year")


def test_mail_inchange_courbe_complete_stockee(monkeypatch, tmp_path):
    monkeypatch.setattr(rs.requests, "get", fake_get())
    history, fetched = rs.fetch_window(TODAY)
    rows, errors = rs.report_rows(SESSION, fetched)
    assert errors == [] and len(rows) == 18                  # même e-mail qu'avant
    assert {r["contrat"] for r in rows if r["marche"] == "Gaz TTF"} == {"Month-Ahead", "Cal-27", "Cal-28"}
    archive.upsert(history, tmp_path / "s.csv")
    stored = archive.load_settlements(marche="Gaz TTF", path=tmp_path / "s.csv")
    assert set(stored.loc[stored["session"] == SESSION, "contrat"]) == {
        "Month-Ahead", "M+2", "M+3", "M+4", "M+5", "M+6", "Cal-27", "Cal-28", "Cal-29"}
    assert "in_report" not in stored.columns


def run_main(monkeypatch, getter):
    monkeypatch.setattr(rs.requests, "get", getter)
    monkeypatch.setattr(rs, "target_session", lambda: SESSION)
    monkeypatch.setattr(rs, "APERCU", True)
    monkeypatch.setattr(rs, "deliver", lambda *m: None)
    monkeypatch.setattr(rs.archive, "upsert", lambda h: ("x", 0, 0))
    monkeypatch.setattr(rs, "date", type("D", (date,), {"today": classmethod(lambda cls: TODAY)}))
    rs.main()


def test_main_sortie_zero_si_collecte_ok(monkeypatch):
    run_main(monkeypatch, fake_get())


def test_main_sortie_non_nulle_si_tout_echoue(monkeypatch):
    with pytest.raises(SystemExit) as exc:
        run_main(monkeypatch, fake_get(wrong_contract=True))
    assert exc.value.code == 1


def test_main_sortie_non_nulle_si_exception_inattendue(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boum")
    monkeypatch.setattr(rs, "fetch_window", boom)
    with pytest.raises(SystemExit) as exc:
        run_main(monkeypatch, fake_get())
    assert exc.value.code == 1


def test_main_tolere_une_donnee_absente(monkeypatch):
    run_main(monkeypatch, fake_get(missing={("EGOH", 202901)}))   # donnée absente : pas une erreur d'appel


def test_collection_failure_seuil():
    def fetched(n_ok, n_ko):
        return {i: {"error": None if i < n_ok else "x"} for i in range(n_ok + n_ko)}
    hist = [{"a": 1}]
    assert rs.collection_failure(hist, fetched(4, 1)) is None   # 20 % : toléré
    assert rs.collection_failure(hist, fetched(3, 2)) is not None
    assert rs.collection_failure([], fetched(1, 0)) is not None


def _row(session=SESSION, short_code="EGOS", maturity="202701", product="Renewable Power", settlement=10.0):
    return {"session": session, "marche": "GO", "contrat": "Cal-27", "echeance": "Cal-27", "commodity": "GO",
            "area": "EU", "product": product, "short_code": short_code, "maturity": maturity,
            "maturity_type": "Year", "settlement": settlement, "devise": "EUR", "unite": "MWh"}


def test_upsert_double_appel_identique_zero_modifiee(tmp_path):
    f = tmp_path / "s.csv"
    rows = [_row(), _row(short_code="EGOH", settlement=11.5)]
    _, changed1, total1 = archive.upsert(rows, f)
    _, changed2, total2 = archive.upsert(rows, f)
    assert (changed1, total1) == (2, 2)
    assert (changed2, total2) == (0, 2)


def test_upsert_correction_d_un_settlement(tmp_path):
    f = tmp_path / "s.csv"
    archive.upsert([_row(), _row(short_code="EGOH", settlement=11.5)], f)
    _, changed, total = archive.upsert([_row(settlement=12.0)], f)
    assert (changed, total) == (1, 2)
    df = archive.load_settlements(path=f).set_index("short_code")
    assert df.loc["EGOS", "settlement"] == 12.0 and df.loc["EGOH", "settlement"] == 11.5


def test_upsert_conserve_les_lignes_absentes_de_rows(tmp_path):
    f = tmp_path / "s.csv"
    archive.upsert([_row(session=date(2026, 10, 12), settlement=9.0)], f)
    _, changed, total = archive.upsert([_row(session=SESSION)], f)
    assert (changed, total) == (1, 2)
    df = archive.load_settlements(path=f)
    assert df["session"].tolist() == [date(2026, 10, 12), SESSION]
    assert df["settlement"].tolist() == [9.0, 10.0]


def test_upsert_refuse_colonnes_absentes_et_doublons(tmp_path):
    f = tmp_path / "s.csv"
    with pytest.raises(ValueError, match="colonnes absentes"):
        archive.upsert([{"session": SESSION, "settlement": 1.0}], f)
    with pytest.raises(ValueError, match="doublons"):
        archive.upsert([_row(), _row(settlement=11.0)], f)
    assert not f.exists()


def test_upsert_csv_corrompu_ne_modifie_pas_le_fichier(tmp_path):
    f = tmp_path / "s.csv"
    content = "session,marche\n2026-10-13,a,b,c\n"
    f.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):                       # pandas.errors.ParserError hérite de ValueError
        archive.upsert([_row()], f)
    assert f.read_text(encoding="utf-8") == content
    assert not f.with_suffix(".csv.tmp").exists()


def test_upsert_csv_sans_colonne_session_leve_une_erreur(tmp_path):
    f = tmp_path / "s.csv"
    content = "marche,settlement\nGO,1.0\n"
    f.write_text(content, encoding="utf-8")
    with pytest.raises(KeyError):
        archive.upsert([_row()], f)
    assert f.read_text(encoding="utf-8") == content
