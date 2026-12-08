from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0007_schema_grants")]

    operations = [
        migrations.AlterField(
            model_name="user", name="role",
            field=models.CharField(choices=[("viewer", "Viewer"), ("editor", "Editor"), ("approver", "Approver"),
                                            ("admin", "Admin"), ("owner", "God admin")],
                                   default="viewer", max_length=16),
        ),
        migrations.AddConstraint(
            model_name="user",
            constraint=models.UniqueConstraint(condition=models.Q(("role", "owner")), fields=("role",),
                                               name="accounts_user_one_owner"),
        ),
    ]
