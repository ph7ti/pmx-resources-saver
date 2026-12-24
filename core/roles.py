from __future__ import annotations

from django.contrib.auth.models import Group

ROLE_ADMIN = "admin"
ROLE_OPERATOR = "operator"
ROLE_VIEWER = "viewer"
ALL_ROLES = (ROLE_ADMIN, ROLE_OPERATOR, ROLE_VIEWER)


def ensure_roles() -> None:
    for role in ALL_ROLES:
        Group.objects.get_or_create(name=role)


def get_user_role(user) -> str | None:
    if not user or not user.is_authenticated:
        return None
    if user.is_superuser:
        return ROLE_ADMIN
    names = set(user.groups.values_list("name", flat=True))
    if ROLE_ADMIN in names:
        return ROLE_ADMIN
    if ROLE_OPERATOR in names:
        return ROLE_OPERATOR
    if ROLE_VIEWER in names:
        return ROLE_VIEWER
    # Authenticated users without explicit group default to viewer (least privilege)
    return ROLE_VIEWER


def is_admin(user) -> bool:
    return get_user_role(user) == ROLE_ADMIN


def is_operator_or_admin(user) -> bool:
    return get_user_role(user) in (ROLE_ADMIN, ROLE_OPERATOR)
