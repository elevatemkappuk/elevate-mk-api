"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path
from config.api_documentation import ProtectedSpectacularAPIView, ProtectedSpectacularRedocView, ProtectedSpectacularSwaggerView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/schema/', ProtectedSpectacularAPIView.as_view(), name='api-schema'),
    path('api/docs/', ProtectedSpectacularSwaggerView.as_view(url_name='api-schema'), name='api-docs'),
    path('api/redoc/', ProtectedSpectacularRedocView.as_view(url_name='api-schema'), name='api-redoc'),
    path('api/v1/', include('accounts.urls')),
    path('api/v1/', include('dashboard.urls')),
    path('api/v1/', include('people.urls')),
    path('api/v1/', include('audit.urls')),
    path('api/v1/', include('memberships.urls')),
    path('api/v1/', include('professional_profiles.urls')),
    path('api/v1/', include('skills.urls')),
    path('api/v1/', include('interests.urls')),
    path('api/v1/', include('tags.urls')),
    path('api/v1/', include('notes.urls')),
    path('api/v1/', include('data_imports.urls')),
    path('api/v1/', include('marketing_preferences.urls')),
    path('api/v1/', include('campaigns.urls')),
    path('api/v1/', include('community.urls')),
    path('api/v1/community/', include('events.consumer_urls')),
    path('api/v1/', include('staff_access.urls')),
    path('api/v1/', include('brevo_marketing.urls')),
    path('api/v1/', include('sponsors.urls')),
    path('api/v1/', include('events.urls')),
]
