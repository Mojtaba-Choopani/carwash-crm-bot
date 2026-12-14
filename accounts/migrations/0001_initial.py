from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
    ]

    operations = [
        migrations.CreateModel(
            name='User',
            fields=[
                ('last_login', models.DateTimeField(blank=True, null=True, verbose_name='last login')),
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('mobile', models.CharField(max_length=11, unique=True)),
                ('is_active', models.BooleanField(default=True)),
                ('password', models.CharField(default='!', editable=False, max_length=128)),
            ],
            options={
                'constraints': [models.CheckConstraint(condition=models.Q(('mobile__regex', '^09[0-9]{9}$')), name='accounts_user_mobile_format'), models.CheckConstraint(condition=models.Q(('password__startswith', '!')), name='accounts_user_password_disabled')],
            },
        ),
    ]
