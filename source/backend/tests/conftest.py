import json
import os

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("isolated-project")
    previous = {name: os.environ.get(name) for name in ("MINGJIAN_ROOT", "MINGJIAN_DATABASE_URL")}
    os.environ["MINGJIAN_ROOT"] = str(root)
    os.environ["MINGJIAN_DATABASE_URL"] = os.environ.get(
        "MINGJIAN_TEST_DATABASE_URL", "sqlite:///.runtime/test.db"
    )
    from mingjian.config import settings
    from mingjian.db import engine, init_db

    settings.cache_clear()
    engine.cache_clear()
    init_db()
    from mingjian.auth import bootstrap_users

    bootstrap_users()
    yield root
    engine().dispose()
    engine.cache_clear()
    settings.cache_clear()
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def synthetic_credit(n=1000):
    """Explicit synthetic fixture, never registered in the real research workspace."""
    rng = np.random.default_rng(402)
    frame = pd.DataFrame(
        {
            "LIMIT_BAL": rng.integers(1, 15, n) * 10000,
            "SEX": rng.integers(1, 3, n),
            "EDUCATION": rng.integers(1, 5, n),
            "MARRIAGE": rng.integers(1, 4, n),
            "AGE": rng.integers(21, 75, n),
        }
    )
    for key in ("PAY_0", "PAY_2", "PAY_3", "PAY_4", "PAY_5", "PAY_6"):
        frame[key] = rng.integers(-2, 5, n)
    for month in range(1, 7):
        frame[f"BILL_AMT{month}"] = rng.integers(-1000, 150000, n)
        frame[f"PAY_AMT{month}"] = rng.integers(0, 25000, n)
    probability = 1 / (1 + np.exp(-(0.7 * frame.PAY_0 - 0.4)))
    frame["target"] = (rng.random(n) < probability).astype(int)
    return frame


@pytest.fixture(scope="session")
def dataset(project):
    from mingjian.data import register_frame

    return register_frame(
        synthetic_credit(),
        "credit",
        {"name": "SYNTHETIC test fixture", "synthetic": True, "source": "test generator, seed 402"},
    )


@pytest.fixture(scope="session")
def trained(project, dataset):
    from mingjian.models import train_family

    return {family: train_family(dataset.id, family) for family in ("logistic", "tree")}


@pytest.fixture
def client(project):
    from mingjian.api import create_app

    credentials = json.loads((project / ".runtime/credentials.json").read_text(encoding="utf-8"))
    with TestClient(create_app()) as current:
        response = current.post(
            "/api/v1/auth/login", json={"username": "admin", "password": credentials["admin"]["password"]}
        )
        assert response.status_code == 200
        current.headers["x-csrf-token"] = response.json()["csrf_token"]
        yield current


@pytest.fixture
def analyst(project):
    from mingjian.api import create_app

    credentials = json.loads((project / ".runtime/credentials.json").read_text(encoding="utf-8"))
    with TestClient(create_app()) as current:
        response = current.post(
            "/api/v1/auth/login", json={"username": "analyst", "password": credentials["analyst"]["password"]}
        )
        current.headers["x-csrf-token"] = response.json()["csrf_token"]
        yield current


@pytest.fixture
def sample(dataset):
    from mingjian.common import plain
    from mingjian.data import load_frame

    frame = load_frame(dataset)
    row = frame[frame.split == "D_gate"].iloc[0]
    return plain(row[[f["key"] for f in dataset.profile["fields"]]].to_dict())


@pytest.fixture
def case(client, dataset, sample):
    response = client.post(
        "/api/v1/cases",
        json={"dataset_id": dataset.id, "title": "Synthetic validation case", "values": sample},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def prediction(client, case, trained):
    response = client.post(
        "/api/v1/predictions", json={"case_id": case["id"], "model_id": trained["tree"].id}
    )
    assert response.status_code == 200, response.text
    return response.json()
