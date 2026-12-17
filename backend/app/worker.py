from celery import Celery
from celery.exceptions import Retry
from celery.signals import worker_process_init

from app.config import get_settings
from app.pipelines import ProcessingError

s = get_settings()
celery_app = Celery("docintel", broker=s.redis_url, backend=s.redis_url)
celery_app.conf.update(
    task_acks_late=True,                 # a crashed worker's job is redelivered
    worker_prefetch_multiplier=1,        # fair scheduling for long OCR jobs
    task_time_limit=3600,                # hard cap; a 1000-page scan can take a while
    task_soft_time_limit=3300,
    broker_connection_retry_on_startup=True,
)


@celery_app.task(name="process_document", bind=True, max_retries=3, default_retry_delay=10)
def process_document(self, doc_id: str):
    from app.tasks import run_document
    try:
        result = run_document(doc_id, final=self.request.retries >= self.max_retries)
        if result == "llm_retry":          # free-tier LLMs rate-limit in bursts: wait and try again
            raise self.retry(countdown=45 * (self.request.retries + 1))
        return result
    except (ProcessingError, Retry):      # Retry must pass through or it would be re-wrapped below
        raise
    except Exception as e:                # transient (DB, network): retry with backoff
        raise self.retry(exc=e, countdown=10 * (self.request.retries + 1))


@worker_process_init.connect
def _preload_models(**_):
    """Load the embedding model inside each forked worker, with few threads.

    Measured: loading torch in the parent and forking made a single-page encode take
    45-65 s (thread oversubscription); a fresh process encodes the same page in <1 s.
    """
    from app import embeddings
    if embeddings.enabled():
        embeddings.init_threads()
        embeddings.embed(["warm up"])
