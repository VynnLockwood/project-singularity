import pytest

from accounts import services
from accounts.models import Role, SchemaGrant, User
from approvals import service as approvals
from mcp_server import tools

pytestmark = [pytest.mark.django_db, pytest.mark.no_default_access]


def make(email, role, **grants):
    user = User.objects.create(username=email, email=email, role=role)
    for schema, level in grants.items():
        SchemaGrant.objects.create(user=user, schema="*" if schema == "all" else schema, role=level)
    return user


@pytest.fixture
def people():
    services.ensure_owner({"owner": "god@acme.co"})
    return {"owner": User.objects.get(email="god@acme.co"), "admin": make("a@acme.co", Role.ADMIN),
            "admin2": make("a2@acme.co", Role.ADMIN), "approver": make("p@acme.co", Role.APPROVER)}


def test_there_is_one_owner_and_the_config_moves_it(people):
    services.ensure_owner({"owner": "a@acme.co"})
    assert list(User.objects.filter(role=Role.OWNER).values_list("email", flat=True)) == ["a@acme.co"]
    assert User.objects.get(email="god@acme.co").role == Role.ADMIN


def test_only_the_owner_makes_and_unmakes_admins(people):
    admin, other, approver, owner = people["admin"], people["admin2"], people["approver"], people["owner"]
    for target, role in ((approver, "admin"), (other, "viewer")):
        with pytest.raises(services.UserManagementDenied, match="god admin"):
            services.change_role(admin, target, role)
    with pytest.raises(services.UserManagementDenied, match="god admin"):
        services.set_user_active(admin, other, False)
    with pytest.raises(services.UserManagementDenied, match="god admin"):
        services.create_user(admin, "new@gmail.com", "admin")
    services.change_role(admin, approver, "editor")   # admins still manage everyone below admin
    services.change_role(owner, approver, "admin")
    services.change_role(owner, approver, "approver")


@pytest.mark.parametrize("who", ["admin", "owner"])
def test_nobody_changes_the_owner(people, who):
    owner = people["owner"]
    with pytest.raises(services.UserManagementDenied):
        services.change_role(people[who], owner, "viewer")
    with pytest.raises(services.UserManagementDenied):
        services.set_user_active(people[who], owner, False)


def test_owner_cannot_be_handed_out(people):
    with pytest.raises(services.UserManagementDenied, match="unknown role"):
        services.change_role(people["owner"], people["admin"], "owner")


def test_a_demoted_admin_keeps_databases_at_the_new_role(people):
    services.change_role(people["owner"], people["admin"], "approver")
    assert list(SchemaGrant.objects.filter(user=people["admin"]).values_list("schema", "role")) == [("*", "approver")]


def test_approver_without_databases_is_told_so_not_to_ask_for_a_role(people):
    out = tools.whoami(people["approver"])
    assert out["databases"] == [] and "no database access" in out["note"]


def test_editor_can_reach_approve_change_over_mcp():
    editor = make("e@acme.co", Role.EDITOR)
    assert tools.allowed(editor, "approve_change") and tools.allowed(editor, "list_pending")


def test_approval_needs_access_to_that_database(people, master):
    from approvals.models import Change

    editor = make("e@acme.co", Role.EDITOR, all="editor")
    change = Change.objects.create(requester=editor, source="mcp", kind="schema", schema="master", status="pending",
                                   original_operations=[{"op": "create_table"}], operations=[{"op": "create_table"}])
    outsider = people["approver"]
    assert not approvals.can_decide(outsider, change) and not approvals.can_see(outsider, change)
    assert approvals.list_changes(outsider)[0] == []
    SchemaGrant.objects.create(user=outsider, schema="master", role="approver")
    assert approvals.can_decide(outsider, change)
    assert approvals.can_decide(people["owner"], change)
    assert not approvals.can_decide(editor, change)
