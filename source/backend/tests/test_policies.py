import pytest
from mingjian.common import DomainError
from mingjian.db import Experiment, Policy, User, transaction
from mingjian.policies import publish_policy
from sqlalchemy import select


def test_partial_development_policy_cannot_be_published(project, dataset, trained):
    with transaction() as session:
        experiment = Experiment(
            dataset_id=dataset.id, kind="review", status="completed", path="test-only", summary={}
        )
        session.add(experiment)
        session.flush()
        policy = Policy(
            model_id=trained["tree"].id,
            experiment_id=experiment.id,
            path="not-a-real-sorter",
            checksum="0" * 64,
            manifest={"full_development_validation": False},
        )
        session.add(policy)
        session.flush()
        actor = session.scalar(select(User).where(User.username == "admin"))
    with pytest.raises(DomainError) as error:
        publish_policy(policy.id, actor.id)
    assert error.value.code == "policy_not_validated"
