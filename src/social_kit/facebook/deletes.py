"""Deleting a post, story or comment under the delete protocol."""

from ..meta.deletes import Deletes
from . import graph
from .models import Deleted

_deletes = Deletes(graph, Deleted, others="Pages")
delete, gone = _deletes.delete, _deletes.gone
