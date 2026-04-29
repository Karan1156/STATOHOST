from django.urls import path
from django.conf import settings
from django.conf.urls.static import static
from . import views

urlpatterns = [
    # Auth
    path('', views.home, name='home'),
    path('register/', views.register, name='register'),
    path('login/', views.user_login, name='login'),
    path('logout/', views.user_logout, name='logout'),
    path('dashboard/', views.dashboard, name='dashboard'),
    
    # File management
    path('upload/', views.upload_file, name='upload'),
    path('upload/drive/', views.upload_from_drive, name='upload_drive'),
    path('file/<str:unique_code>/', views.view_file, name='file_detail'),
    path('file/<str:unique_code>/download/', views.download_file, name='download'),
    path('file/<str:unique_code>/delete/', views.delete_file, name='delete_file'),
    
    # Analytics routes (ADD THESE IF MISSING)
    path('file/<str:unique_code>/analytics/', views.file_analytics, name='file_analytics'),
    path('api/file/<str:unique_code>/stats/', views.api_file_stats, name='api_file_stats'),
    path('api/user/stats/', views.api_user_stats, name='api_user_stats'),
    
    # Website serving
    path('site/<str:unique_code>/', views.serve_website, name='serve_website'),
    path('site-content/<str:unique_code>/', views.serve_site_content, name='serve_site_content'),
    path('site-content/<str:unique_code>/<path:file_path>', views.serve_site_content, name='serve_site_file'),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)