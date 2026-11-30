"""In-memory stand-in for K8sTrainingClient, used by the HTTP and reconciler tests."""
from executor.k8s import NotFound


class FakeTrainingClient:
    def __init__(self):
        self.jobs = {}          # taskId -> job dict (contract status fields)
        self.created = []       # rendered request bodies
        self.stopped = []
        self.tokens = {}        # taskId -> callback token
        self.log_lines = [b"step 1\n", b"step 2\n"]

    # training contract
    def create_run(self, body):
        from executor.config import Config
        from executor.jobspec import job_name, render_job
        render_job(body, Config())  # same validation the real client runs first
        name = job_name(body["runId"], body["attempt"])
        if name in self.jobs:  # idempotent, like the real client on a 409 from the API
            return name
        self.created.append(body)
        self.jobs[name] = {"taskId": name, "state": "PENDING", "runId": body["runId"],
                           "attempt": body["attempt"], "callbackUrl": body["callbackUrl"]}
        self.tokens[name] = body["callbackToken"]
        return name

    def get_status(self, task_id):
        if task_id not in self.jobs:
            raise NotFound(task_id)
        return dict(self.jobs[task_id])

    def stop(self, task_id):
        self.stopped.append(task_id)
        self.jobs.pop(task_id, None)

    def logs(self, task_id, tail=None, follow=False):
        if task_id not in self.jobs:
            raise NotFound(task_id)
        yield from self.log_lines

    def capacity(self):
        return {"pools": [], "freeGpus": 8, "totalGpus": 8}

    def health(self):
        return {"kubernetesApi": "UP"}

    # reconciler
    def list_managed_jobs(self):
        return [dict(j) for j in self.jobs.values()]

    def callback_token(self, task_id):
        return self.tokens.get(task_id)
