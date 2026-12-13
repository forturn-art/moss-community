from django.db import migrations, models


def require_clean_community_catalog(apps, schema_editor):
    # The first community version begins with an empty catalogue. Existing private
    # catalogues require a separate access-policy migration by their own operator.
    if apps.get_model('market', 'Item').objects.using(schema_editor.connection.alias).exists():
        raise RuntimeError('Initialize a new community catalogue in an empty data directory.')


class Migration(migrations.Migration):
    dependencies = [('market', '0003_operation_closure')]
    operations = [
        migrations.AddField(
            model_name='item', name='customer_access',
            field=models.JSONField(blank=True, default=None, null=True),
        ),
        migrations.AddField(
            model_name='item', name='audience_revision',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunPython(require_clean_community_catalog, migrations.RunPython.noop),
    ]
