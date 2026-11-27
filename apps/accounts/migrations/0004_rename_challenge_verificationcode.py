from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("accounts", "0003_deletedaccount")]

    operations = [
        migrations.RenameModel(old_name="Challenge", new_name="VerificationCode"),
    ]
