from celery import Celery

from mingjian.config import settings

celery_app = Celery("mingjian", broker=settings().broker_url)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={
        "visibility_timeout": 14400,
        "socket_connect_timeout": 3,
        "socket_timeout": 3,
        "global_keyprefix": settings().broker_key_prefix,
    },
    broker_connection_timeout=3,
    broker_connection_retry_on_startup=True,
    task_publish_retry=False,
    task_reject_on_worker_lost=True,
    task_ignore_result=True,
)


@celery_app.task(name="mingjian.execute")
def execute(job_id):
    from mingjian.jobs import execute_isolated

    execute_isolated(job_id)
