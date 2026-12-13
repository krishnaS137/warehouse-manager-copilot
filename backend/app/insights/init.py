from app.insights import inbound, labour, orders, priorities, stock  # noqa: F401  (importing registers every insight)
from app.insights.base import REGISTRY, run  # noqa: F401