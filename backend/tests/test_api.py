import os
from math import isclose
import tempfile
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

root = Path(tempfile.mkdtemp(prefix="agri-api-test-"))
os.environ["DATABASE_URL"] = f"sqlite:///{(root / 'test.db').as_posix()}"
os.environ["DATA_DIR"] = str(root / "data")
os.environ["ARTIFACT_DIR"] = str(root / "artifacts")
os.environ["JWT_SECRET"] = "test-only-secret-with-more-than-32-characters"
os.environ["ENABLE_DEMO_DATA"] = "true"

from fastapi.testclient import TestClient
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import User
from app.security import hasher

Base.metadata.create_all(engine)
with SessionLocal() as db:
    db.add(User(email="admin@example.test", name="Admin", role="admin", password_hash=hasher.hash("strong-password-123")))
    db.add(User(email="viewer@example.test", name="Viewer", role="viewer", password_hash=hasher.hash("strong-password-123")))
    db.commit()

def login(client, email="admin@example.test"):
    response = client.post("/api/auth/login", json={"email": email, "password": "strong-password-123"})
    assert response.status_code == 200
    return {"X-CSRF-Token": client.cookies.get("csrf_token")}

def test_auth_rbac_and_audit():
    with TestClient(app) as client:
        assert client.get("/api/dashboard").status_code == 401
        assert client.post("/api/auth/login", json={"email": "admin@example.test", "password": "wrong"}).status_code == 401
        headers = login(client, "viewer@example.test")
        assert client.post("/api/datasets/demo", headers=headers).status_code == 403
        assert client.get("/api/audit").status_code == 403
        old_token = client.cookies.get("session")
        assert client.post("/api/auth/logout", headers=headers).status_code == 200
        client.cookies.set("session", old_token)
        assert client.get("/api/auth/me").status_code == 401
        client.cookies.delete("session")
        headers = login(client)
        assert client.post("/api/audit/navigation", json={"module": "dashboard", "direction": "enter"}, headers=headers).status_code == 200
        events = client.get("/api/audit").json()
        assert any(x["action"] == "auth.failed" for x in events)
        assert any(x["action"] == "navigation.enter" for x in events)

def test_assistant_commands_gemini_and_audit(monkeypatch):
    import httpx
    from app import assistant

    calls = []
    def provider(url, **kwargs):
        calls.append(kwargs)
        assert url.startswith("https://generativelanguage.googleapis.com/")
        assert kwargs["headers"]["x-goog-api-key"] == "test-key"
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "candidates": [{"content": {"parts": [{"text": "Example answer"}]}}],
        })

    monkeypatch.setenv("API_GEMINI", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setattr(assistant.httpx, "post", provider)
    with TestClient(app) as client:
        path = "/api/assistant/ask"
        assert client.post(path, json={"question": "Modo oscuro"}).status_code == 401
        headers = login(client)
        for question, expected in [("¡Modo oscuro!", "theme.dark"), ("Cambia a Inglés", "language.en"),
                                   ("Light mode", "theme.light"), ("Switch to Spanish", "language.es")]:
            response = client.post(path, headers=headers, json={"question": question, "mode": "gemini", "channel": "voice"})
            assert response.status_code == 200
            assert response.json()["action"] == expected
        assert not calls
        assert client.post("/api/audit/preferences", headers=headers, json={"action": "theme.dark"}).status_code == 200
        assert client.post("/api/audit/preferences", headers=headers, json={"action": "admin"}).status_code == 422
        question = "What is crop yield?"
        response = client.post(path, headers=headers, json={"question": question, "mode": "gemini", "language": "en"})
        assert response.json() == {"answer": "Example answer", "sources": [], "mode": "gemini"}
        assert calls[0]["json"]["contents"] == [{"parts": [{"text": question}]}]
        voice = "/api/assistant/transcribe"
        assert client.post(voice, headers=headers, json={"audio": "!!!!", "mime_type": "audio/ogg"}).status_code == 422
        response = client.post(voice, headers=headers, json={"audio": "VEVTVA==", "mime_type": "audio/ogg"})
        assert response.json() == {"text": "Example answer"}
        assert calls[-1]["json"]["contents"][0]["parts"][0] == {"inline_data": {"mime_type": "audio/ogg", "data": "VEVTVA=="}}
        monkeypatch.setenv("API_GEMINI", "")
        assert client.post(path, headers=headers, json={"question": question, "mode": "gemini"}).status_code == 503
        events = client.get("/api/audit").json()
        assert any(x["action"] == "assistant.command" and x["detail"]["channel"] == "voice" for x in events)
        assert any(x["action"] == "preferences.change" for x in events)
        assert any(x["action"] == "assistant.error" for x in events)
        assert any(x["action"] == "assistant.transcribe" for x in events)
        assert question not in str(events) and "Example answer" not in str(events)


def test_optuna_experiment_round_trip():
    with TestClient(app) as client:
        headers = login(client)
        dataset = client.post("/api/datasets/demo", headers=headers).json()
        body = {"dataset_id": dataset["id"], "model_type": "RandomForest", "tuning_trials": 1}
        response = client.post("/api/experiments", headers=headers, json=body)
        assert response.status_code == 202, response.text
        experiment = client.get(f"/api/experiments/{response.json()['id']}").json()
        assert experiment["status"] == "completed", experiment.get("error")
        assert experiment["split_info"]["optimization"]["best_parameters"]
        assert experiment["metrics"]["baseline_test"]["n"] > 0
        model = next(m for m in client.get("/api/models").json()
                     if m["experiment_id"] == experiment["id"])
        options = client.get(f"/api/models/{model['id']}/prediction-inputs")
        assert options.status_code == 200, options.text
        assert {r["evaluation_role"] for r in options.json()["records"]} == {"train", "validation", "test"}
        invalid = client.post("/api/experiments", headers=headers,
                              json={**body, "tuning_trials": 0, "hyperparameters": {"n_jobs": 1000}})
        assert invalid.status_code == 422


def test_research_workspace_end_to_end():
    with TestClient(app) as client:
        headers = login(client)
        dataset = client.post("/api/datasets/demo", headers=headers).json()
        profile = client.get(f"/api/research/datasets/{dataset['id']}/profile")
        assert profile.status_code == 200, profile.text
        assert profile.json()["histograms"]["yield_t_ha"]
        changed = client.patch(f"/api/research/datasets/{dataset['id']}/metadata", headers=headers,
                               json={"name": "Research fixture", "source": "synthetic_demo", "license": "test", "provenance": "test-only"})
        assert changed.status_code == 200
        identities = []
        for kind in ("RandomForest", "XGBoost"):
            response = client.post("/api/experiments", headers=headers,
                                   json={"dataset_id": dataset["id"], "model_type": kind})
            experiment = client.get(f"/api/experiments/{response.json()['id']}").json()
            assert experiment["status"] == "completed", experiment.get("error")
            model = next(m for m in client.get("/api/models").json() if m["experiment_id"] == experiment["id"])
            identities.append(model["id"])
        model_id = identities[0]
        base = f"/api/research/models/{model_id}"
        evaluation = client.get(base + "/evaluation")
        assert evaluation.status_code == 200, evaluation.text
        assert evaluation.json()["interval"]["available"]
        importance = client.get(base + "/permutation")
        assert importance.status_code == 200 and importance.json()["values"]
        attribution = client.post(base + "/explain", headers=headers, json={"record_id": 0})
        assert attribution.status_code == 200, attribution.text
        assert abs(attribution.json()["additivity_error"]) < 1e-6
        features = client.get(f"/api/models/{model_id}/prediction-inputs/0").json()["features"]
        batch = client.post(base + "/batch", headers=headers, json={"records": [features, features]})
        assert batch.status_code == 200 and len(batch.json()["predictions"]) == 2
        assert batch.json()["predictions"][0]["interval"] is not None
        assert client.get(base + "/template.csv").status_code == 200
        report = client.get(base + "/report.json")
        assert report.status_code == 200, report.text
        assert report.json()["dataset"]["name"] == "Research fixture"
        figure = client.get(base + "/figure/residuals.png")
        assert figure.status_code == 200 and figure.content.startswith(b"\x89PNG")
        comparison = client.post("/api/research/compare", headers=headers, json={"model_ids": identities})
        assert comparison.status_code == 200, comparison.text
        assert len(comparison.json()["pairwise"]) == 1
        assert 0 <= comparison.json()["pairwise"][0]["p_holm"] <= 1
        assert client.get("/api/research/runtime").status_code == 200
        login(client, "viewer@example.test")
        viewer_headers = {"X-CSRF-Token": client.cookies.get("csrf_token")}
        assert client.post(base + "/batch", headers=viewer_headers, json={"records": [features]}).status_code == 403
        assert client.patch(f"/api/research/datasets/{dataset['id']}/metadata", headers=viewer_headers,
                            json={"name": "bad", "source": "bad", "license": "", "provenance": ""}).status_code == 403


def test_cancel_and_resume_persisted_search(monkeypatch):
    from app.ml import tuning
    from app.models import Experiment
    original = tuning.optimize
    def interrupt_once(*args, **kwargs):
        progress = kwargs["progress"]
        def cancel(update):
            with SessionLocal() as db:
                task = db.query(Experiment).filter(Experiment.status == "running").one()
                task.status = "cancel_requested"
                db.commit()
            progress(update)
        kwargs["progress"] = cancel
        return original(*args, **kwargs)
    with TestClient(app) as client:
        headers = login(client)
        dataset = client.post("/api/datasets/demo", headers=headers).json()
        monkeypatch.setattr(tuning, "optimize", interrupt_once)
        response = client.post("/api/experiments", headers=headers, json={
            "dataset_id": dataset["id"], "model_type": "RandomForest", "tuning_trials": 1,
            "outer_folds": 2, "inner_folds": 2})
        identity = response.json()["id"]
        experiment = client.get(f"/api/experiments/{identity}").json()
        assert experiment["status"] == "cancelled", experiment
        monkeypatch.setattr(tuning, "optimize", original)
        resumed = client.post(f"/api/research/experiments/{identity}/resume", headers=headers)
        assert resumed.status_code == 202, resumed.text
        experiment = client.get(f"/api/experiments/{identity}").json()
        assert experiment["status"] == "completed", experiment.get("error")
        trials = client.get(f"/api/research/experiments/{identity}/trials")
        assert trials.status_code == 200, trials.text
        assert len(trials.json()["studies"]) == 3

def test_demo_train_predict_and_reports():
    with TestClient(app) as client:
        headers = login(client)
        dataset_response = client.post("/api/datasets/demo", headers=headers)
        assert dataset_response.status_code == 201, dataset_response.text
        dataset = dataset_response.json()
        assert dataset["synthetic"] is True
        assert dataset["row_count"] > 0
        assert client.get("/api/parcels").json()
        run = client.post("/api/experiments", headers=headers, json={"dataset_id": dataset["id"], "model_type": "RandomForest", "seed": 42})
        assert run.status_code == 202, run.text
        experiment = client.get(f"/api/experiments/{run.json()['id']}").json()
        assert experiment["status"] == "completed", experiment.get("error")
        model = client.get("/api/models").json()[0]
        comparison = client.get(f"/api/statistics/compare?dataset_id={dataset['id']}&validation=parcel&seed=42")
        assert comparison.status_code == 409
        assert "XGBoost" in comparison.json()["detail"]["missing_models"]
        importance = client.get(f"/api/models/{model['id']}/importance")
        assert importance.status_code == 200
        assert importance.json()["values"]
        assert importance.json()["causal"] is False
        row = __import__("pandas").read_csv(__import__("app.main", fromlist=["DATA_DIR"]).DATA_DIR / next(x.name for x in __import__("app.main", fromlist=["DATA_DIR"]).DATA_DIR.iterdir() if x.name.startswith("demo-"))).iloc[0]
        features = {name: (str(row[name]) if name in {"crop", "region", "campaign"} else float(row[name])) for name in model["feature_names"]}
        predicted = client.post("/api/predictions", headers=headers, json={"model_id": model["id"], "features": features})
        assert predicted.status_code == 201, predicted.text
        assert predicted.json()["synthetic"] is True
        assert predicted.json()["warnings"]
        options = client.get(f"/api/models/{model['id']}/prediction-inputs")
        assert options.status_code == 200, options.text
        assert options.json()["dataset_id"] == dataset["id"]
        assert len(options.json()["records"]) == dataset["row_count"]
        assert {item["evaluation_role"] for item in options.json()["records"]} == {"train", "validation", "test"}
        assert "yield_t_ha" not in options.text and "observed_yield" not in options.text
        detail = client.get(f"/api/models/{model['id']}/prediction-inputs/0")
        assert detail.status_code == 200, detail.text
        assert detail.json()["features"] == features
        automatic = client.post("/api/predictions", headers=headers,
                                json={"model_id": model["id"], "record_id": 0})
        assert automatic.status_code == 201, automatic.text
        assert isclose(automatic.json()["yield_t_ha"], predicted.json()["yield_t_ha"], abs_tol=1e-10)
        parcel = next(p for p in client.get("/api/parcels").json() if p["id"] == automatic.json()["parcel_id"])
        assert parcel["dataset_id"] == dataset["id"] and parcel["external_id"] == str(row.parcel_id)
        assert any("histórico" in warning for warning in automatic.json()["warnings"])
        assert client.get(f"/api/models/{model['id']}/prediction-inputs/999999").status_code == 404
        assert client.post("/api/predictions", headers=headers, json={"model_id": model["id"]}).status_code == 422
        assert client.post("/api/predictions", headers=headers, json={
            "model_id": model["id"], "record_id": 0, "features": features}).status_code == 422
        from app.models import Dataset
        with SessionLocal() as db:
            source_path = Path(db.get(Dataset, dataset["id"]).file_path)
        original = source_path.read_bytes()
        try:
            source_path.write_bytes(original + b"\n")
            assert client.get(f"/api/models/{model['id']}/prediction-inputs").status_code == 409
            assert client.post("/api/predictions", headers=headers, json={
                "model_id": model["id"], "record_id": 0}).status_code == 409
        finally:
            source_path.write_bytes(original)
        for ext, signature in (("pdf", b"%PDF"), ("docx", b"PK"), ("xlsx", b"PK")):
            response = client.get(f"/api/reports/scientific.{ext}")
            assert response.status_code == 200
            assert response.content.startswith(signature)

def test_bootstrap_handles_windows_line_ending(monkeypatch):
    from app import bootstrap
    monkeypatch.setattr("sys.argv", ["bootstrap", "--email", "new-admin@example.test"])
    monkeypatch.setattr(bootstrap.getpass, "getpass", lambda prompt: "strong-password-456\r")
    bootstrap.main()
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == "new-admin@example.test").one()
        assert hasher.verify("strong-password-456", user.password_hash)

def test_login_rate_limit():
    with TestClient(app) as client:
        for _ in range(5):
            response = client.post("/api/auth/login", json={"email": "unknown@example.test", "password": "wrong"})
            assert response.status_code == 401
        response = client.post("/api/auth/login", json={"email": "unknown@example.test", "password": "wrong"})
        assert response.status_code == 429


def test_import_csv_and_reject_invalid_schema():
    with TestClient(app) as client:
        headers = login(client)
        csv_bytes = (
            "parcel_id,crop,region,campaign,yield_t_ha,ndvi_t0,ndvi_t1\n"
            "P001,maize,costa,2025,5.2,0.31,0.68\n"
            "P002,maize,costa,2025,5.5,0.35,0.71\n"
            "P003,maize,sierra,2024,4.3,0.28,0.59\n"
        ).encode("utf-8")
        imported = client.post(
            "/api/datasets/import", headers=headers,
            files={"file": ("parcelas.csv", csv_bytes, "text/csv")},
            data={"source_name": "Censo local", "license_name": "Uso institucional", "provenance_note": "Registros de campo declarados por el usuario"},
        )
        assert imported.status_code == 201, imported.text
        assert imported.json()["row_count"] == 3
        assert imported.json()["synthetic"] is False
        assert imported.json()["source"] == "Censo local"
        assert imported.json()["license"] == "Uso institucional"
        assert imported.json()["provenance"] == "Registros de campo declarados por el usuario"
        assert len([x for x in client.get("/api/parcels").json() if x["dataset_id"] == imported.json()["id"]]) == 3
        scientific = client.get("/api/reports/scientific.docx")
        with ZipFile(BytesIO(scientific.content)) as document:
            body = document.read("word/document.xml").decode("utf-8")
        assert "Censo local" in body and "Uso institucional" in body
        assert "Registros de campo declarados por el usuario" in body

        invalid = client.post(
            "/api/datasets/import", headers=headers,
            files={"file": ("invalid.csv", b"parcel_id,yield_t_ha\nP1,5\n", "text/csv")},
        )
        assert invalid.status_code == 422


def test_research_mode_excludes_synthetic_history(monkeypatch):
    import app.main as main_module
    from app.models import Dataset
    with TestClient(app) as client:
        headers = login(client)
        demo = client.post("/api/datasets/demo", headers=headers).json()
        run = client.post("/api/experiments", headers=headers, json={
            "dataset_id": demo["id"], "model_type": "RandomForest", "seed": 42})
        assert run.status_code == 202, run.text
        model = next(m for m in client.get("/api/models").json() if m["experiment_id"] == run.json()["id"])
        predicted = client.post("/api/predictions", headers=headers, json={"model_id": model["id"], "record_id": 0})
        assert predicted.status_code == 201, predicted.text
        imported = client.post("/api/datasets/import", headers=headers,
            files={"file": ("research-scope-fixture.csv", (
                "parcel_id,crop,region,campaign,yield_t_ha,ndvi_t0\n"
                "R1,wheat,A,2020,5,0.3\nR2,wheat,A,2021,6,0.4\nR3,wheat,B,2022,7,0.5\n"
            ).encode(), "text/csv")})
        assert imported.status_code == 201, imported.text
        monkeypatch.setattr(main_module, "DEMO_DATA_ENABLED", False)
        rows = client.get("/api/datasets").json()
        assert any(d["id"] == imported.json()["id"] for d in rows)
        assert rows and all(d["synthetic"] is False for d in rows)
        assert not any(e["dataset_id"] == demo["id"] for e in client.get("/api/experiments").json())
        assert all(m["synthetic"] is False for m in client.get("/api/models").json())
        assert all(p["synthetic"] is False for p in client.get("/api/predictions").json())
        assert client.get(f"/api/parcels?dataset_id={demo['id']}").json() == []
        dashboard = client.get("/api/dashboard").json()
        assert dashboard["datasets"] == len(rows)
        assert dashboard["models"] == len(client.get("/api/models").json())
        assert dashboard["synthetic_data_present"] is False
        assert client.post("/api/datasets/demo", headers=headers).status_code == 404
        assert client.post("/api/experiments", headers=headers, json={
            "dataset_id": demo["id"], "model_type": "RandomForest"}).status_code == 404
        assert client.get(f"/api/experiments/{run.json()['id']}").status_code == 404
        assert client.get(f"/api/models/{model['id']}/prediction-inputs").status_code == 404
        assert client.post("/api/predictions", headers=headers, json={
            "model_id": model["id"], "record_id": 0}).status_code == 404
        scientific = client.get("/api/reports/scientific.docx")
        with ZipFile(BytesIO(scientific.content)) as document:
            body = document.read("word/document.xml").decode("utf-8")
        assert "research-scope-fixture.csv" in body and "Demostración sintética" not in body
        with SessionLocal() as db:
            assert db.get(Dataset, demo["id"]) is not None  # History was not deleted.


def test_publication_authentication_declared_files_and_integrity(tmp_path, monkeypatch):
    import hashlib
    import json
    import app.publication as publication
    root = tmp_path / "publication"
    root.mkdir()
    image = root / "figure.png"
    content = b"\x89PNG\r\n\x1a\nresearch-fixture"
    image.write_bytes(content)
    catalogue = {"figures": [{"id": i} for i in range(1, 4)],
                 "tables": [{"id": i} for i in range(1, 6)],
                 "files": {"figure.png": {"path": "figure.png", "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest()}}}
    manifest = root / "catalogo_publicacion.json"
    manifest.write_text(json.dumps(catalogue))
    monkeypatch.setattr(publication, "PUBLICATION_DIR", root)
    with TestClient(app) as client:
        assert client.get("/api/publication").status_code == 401
        login(client, "viewer@example.test")
        response = client.get("/api/publication")
        assert response.status_code == 200
        assert "path" not in response.json()["files"]["figure.png"]
        response = client.get("/api/publication/files/figure.png?download=true")
        assert response.status_code == 200 and response.content == content
        assert "attachment" in response.headers["content-disposition"]
        assert client.get("/api/publication/files/.env").status_code == 404
        image.write_bytes(content + b"changed")
        assert client.get("/api/publication/files/figure.png").status_code == 409
        catalogue["files"]["figure.png"]["path"] = "../private.png"
        (tmp_path / "private.png").write_bytes(content)
        manifest.write_text(json.dumps(catalogue))
        assert client.get("/api/publication/files/figure.png").status_code == 404
        manifest.write_text(json.dumps({**catalogue, "figures": []}))
        assert client.get("/api/publication").status_code == 503
        manifest.unlink()
        assert client.get("/api/publication").status_code == 503
