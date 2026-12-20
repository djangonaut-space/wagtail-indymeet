import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


class ApiSession(requests.Session):
    """A requests session with the defaults every external API client needs.

    Rate limits and server errors are retried with a backoff, and every request
    has a timeout unless the caller passes its own.
    """

    default_timeout = 10

    def __init__(self) -> None:
        super().__init__()
        retry = Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        )
        self.mount("https://", HTTPAdapter(max_retries=retry))

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", self.default_timeout)
        return super().request(method, url, **kwargs)
