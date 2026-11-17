from django.conf import settings


def security_warnings(request):
    return {
        'using_default_secret_key': getattr(
            settings, 'USING_DEFAULT_SECRET_KEY', False
        ),
    }
