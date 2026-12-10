from enum import Enum


class ActionCode(str, Enum):
    """
    Action codes that currently have an implemented approval handler.

    Add a code here only when its protected handler and tests exist.
    """

    CHANGE_ORDER_PRIORITY = "ACT-22"