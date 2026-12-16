import csv

from testloglayici import config, store
from testloglayici.export import csv_writer


def test_safe_names():
    assert store.safe_folder_name("Pompa Basınç Testi") == "Pompa_Basinc_Testi"
    assert store.safe_folder_name("  ../..\\x:y  ") == "x_y"
    assert store.safe_folder_name("") == "Test"
    assert store.safe_file_name("Ahmet Çelik") == "Ahmet Çelik"
    assert store.safe_file_name('a/b:c*?"') == "a_b_c_"
    assert store.safe_file_name("CON") == "_CON"


def test_time_format():
    assert store.format_elapsed(3725.9) == "01:02:05"
    assert store.format_clock("2026-12-15T13:58:14.000", 61) == "13:59:15"


def test_create_test_dir_unique(tmp_path):
    a = store.create_test_dir(tmp_path, "Deneme")
    b = store.create_test_dir(tmp_path, "Deneme")
    assert a != b and a.name.endswith("_Deneme") and (a / store.RAW_DIR).is_dir()


def test_resolve_rejects_traversal(tmp_path):
    d = store.create_test_dir(tmp_path, "X")
    store.save_test(d, {"name": "X"})
    assert store.resolve_test_dir(tmp_path, d.name) == d.resolve()
    for bad in ["..", "../etc", "a/b", "C:\\x", ""]:
        assert store.resolve_test_dir(tmp_path, bad) is None


def test_part_offsets_and_duration():
    t = {"parts": [{"start_elapsed": 0, "frames": 16000 * 900}, {"start_elapsed": 960, "frames": 16000 * 10}]}
    assert store.part_audio_offsets(t) == [0.0, 900.0]
    assert store.total_audio_seconds(t) == 910.0
    assert store.test_duration(t) == 970.0  # 60 sn mikrofon kopması dahil


def test_csv_export_excel_turkish(tmp_path):
    analysis = {
        "speakers": [{"id": "SPEAKER_00", "name": "Ahmet Çelik"}, {"id": "SPEAKER_01", "name": None}],
        "segments": [
            {"speaker": "SPEAKER_00", "clock": "13:58:14", "start_elapsed": 5, "text": "Vana açıldı, basınç 5 bar."},
            {"speaker": "SPEAKER_01", "clock": "13:58:20", "start_elapsed": 11, "text": "=1+1 kavitasyon şüphesi"},
        ],
        "csv_files": ["Eski İsim.csv"],
    }
    (tmp_path / "Eski İsim.csv").write_text("x")
    files = csv_writer.export(tmp_path, analysis, [{"elapsed": 8, "clock": "13:58:17", "note": ""}])
    assert files == ["tum_konusmalar.csv", "Ahmet Çelik.csv", "SPEAKER_01.csv"]
    assert not (tmp_path / "Eski İsim.csv").exists()
    raw = (tmp_path / "tum_konusmalar.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    rows = list(csv.reader((tmp_path / "tum_konusmalar.csv").read_text(encoding="utf-8-sig").splitlines(), delimiter=";"))
    assert rows[0] == ["Saat", "Gecen_Sure", "Konusmaci", "Metin"]
    assert rows[1] == ["13:58:14", "00:00:05", "Ahmet Çelik", "Vana açıldı, basınç 5 bar."]
    assert rows[2][2] == "İŞARETÇİ"
    assert rows[3][3].startswith("'=")  # formül enjeksiyonu engellendi
    own = (tmp_path / "Ahmet Çelik.csv").read_text(encoding="utf-8-sig")
    assert "kavitasyon" not in own


def test_same_name_merges_speakers(tmp_path):
    analysis = {
        "speakers": [{"id": "SPEAKER_00", "name": "Ahmet"}, {"id": "SPEAKER_01", "name": "Ahmet"}],
        "segments": [
            {"speaker": "SPEAKER_00", "clock": "10:00:00", "start_elapsed": 1, "text": "a"},
            {"speaker": "SPEAKER_01", "clock": "10:00:05", "start_elapsed": 6, "text": "b"},
        ],
    }
    files = csv_writer.export(tmp_path, analysis, [])
    assert files == ["tum_konusmalar.csv", "Ahmet.csv"]
    assert len((tmp_path / "Ahmet.csv").read_text(encoding="utf-8-sig").splitlines()) == 3


def test_glossary_prompt_limit():
    p = config.glossary_prompt(["kavitasyon"] * 200)
    assert len(p) <= config.GLOSSARY_MAX_CHARS and p.startswith("kavitasyon, ")
    assert len(config.glossary_prompt(config.DEFAULT_GLOSSARY).split(", ")) == len(config.DEFAULT_GLOSSARY)


def test_config_install_info(tmp_path, monkeypatch):
    from testloglayici import paths
    from testloglayici.jsonio import write_json

    info = tmp_path / "install.json"
    monkeypatch.setattr(paths, "install_info_file", lambda: info)
    write_json(info, {"port": 9123, "install_id": "a"})
    assert config.apply_install_info()["port"] == 9123
    config.update(port=9999)  # kullanıcı sonradan değiştirdi
    assert config.apply_install_info()["port"] == 9999  # aynı kurulum: dokunma
    write_json(info, {"port": 9200, "install_id": "b"})  # yeni kurulum
    assert config.apply_install_info()["port"] == 9200


def test_migrate_medium_to_turbo():
    from testloglayici.jsonio import write_json
    from testloglayici import paths

    write_json(paths.config_file(), {"port": 8765, "model": "medium", "glossary": config._OLD_DEFAULT_GLOSSARY})
    config.apply_install_info()
    assert config.load()["model"] == "large-v3-turbo"
    assert config.load()["glossary"] == config.DEFAULT_GLOSSARY
    config.update(model="medium")  # kullanıcı sonradan bilerek seçti
    config.apply_install_info()
    assert config.load()["model"] == "medium"
