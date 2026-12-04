"""Deleting a post or reply under the delete protocol."""

from ..meta.deletes import Deletes
from . import graph
from .models import Deleted

_deletes = Deletes(graph, Deleted, others="Threads accounts")
delete, gone = _deletes.delete, _deletes.gone
