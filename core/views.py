import os
import re
import mimetypes
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import login, authenticate, logout
from django.http import HttpResponse, FileResponse, Http404, JsonResponse
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import models
from django.views.decorators.cache import cache_control
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone
from datetime import timedelta

from .models import UploadedFile, UserProfile, DailyVisit, VisitLog
from .forms import UserRegisterForm, FileUploadForm, DriveLinkForm
from .utils import (
    download_from_drive, get_file_tree, track_visit, 
    get_visits_stats, get_realtime_stats, get_hourly_stats_today,
    get_client_ip
)

# ============ HELPER FUNCTIONS ============

def find_index_file(extract_path):
    """Find index.html in extracted folder"""
    # Check common index files
    index_names = ['index.html', 'index.htm', 'default.html', 'home.html', 'main.html']
    
    for name in index_names:
        root_index = os.path.join(extract_path, name)
        if os.path.exists(root_index):
            return root_index
    
    # Search recursively
    for root, dirs, files in os.walk(extract_path):
        for file in files:
            if file.lower() in index_names:
                return os.path.join(root, file)
    
    return None

def fix_html_paths(html_content, base_url):
    """Fix resource paths in HTML"""
    # Fix src attributes (images, scripts, etc.)
    html_content = re.sub(
        r'(src=["\'])(?!https?://|//|data:|#|javascript:|mailto:|tel:)([^"\']+)(["\'])',
        f'\\1{base_url}\\2\\3',
        html_content,
        flags=re.IGNORECASE
    )
    
    # Fix href attributes (links, CSS, etc.)
    html_content = re.sub(
        r'(href=["\'])(?!https?://|//|mailto:|tel:|#|javascript:)([^"\']+)(["\'])',
        f'\\1{base_url}\\2\\3',
        html_content,
        flags=re.IGNORECASE
    )
    
    # Fix CSS @import statements
    html_content = re.sub(
        r'(@import\s+["\'])(?!https?://|//)([^"\']+)(["\'])',
        f'\\1{base_url}\\2\\3',
        html_content,
        flags=re.IGNORECASE
    )
    
    # Fix CSS url() references
    html_content = re.sub(
        r'(url\([\'"]?)(?!https?://|//|data:|#)([^\)\'"]+)([\'"]?\))',
        f'\\1{base_url}\\2\\3',
        html_content,
        flags=re.IGNORECASE
    )
    
    return html_content

def get_content_type(file_path):
    """Get proper MIME type for file"""
    content_type, encoding = mimetypes.guess_type(file_path)
    if content_type:
        return content_type
    
    # Fallback MIME types
    ext = os.path.splitext(file_path)[1].lower()
    mime_map = {
        '.css': 'text/css',
        '.js': 'application/javascript',
        '.html': 'text/html',
        '.htm': 'text/html',
        '.png': 'image/png',
        '.jpg': 'image/jpeg',
        '.jpeg': 'image/jpeg',
        '.gif': 'image/gif',
        '.svg': 'image/svg+xml',
        '.webp': 'image/webp',
        '.ico': 'image/x-icon',
        '.json': 'application/json',
        '.xml': 'application/xml',
        '.txt': 'text/plain',
        '.pdf': 'application/pdf',
        '.woff': 'font/woff',
        '.woff2': 'font/woff2',
        '.ttf': 'font/ttf',
        '.eot': 'application/vnd.ms-fontobject',
        '.otf': 'font/otf',
    }
    return mime_map.get(ext, 'application/octet-stream')

def serve_file_download(uploaded_file):
    """Serve file as download"""
    file_path = uploaded_file.file.path
    if os.path.exists(file_path):
        response = FileResponse(open(file_path, 'rb'))
        response['Content-Disposition'] = f'attachment; filename="{uploaded_file.original_filename}"'
        return response
    raise Http404("File not found")

# ============ AUTHENTICATION VIEWS ============

def home(request):
    """Home page"""
    return render(request, 'index.html')

def register(request):
    """User registration"""
    if request.method == 'POST':
        form = UserRegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            # Create user profile
            UserProfile.objects.create(user=user)
            login(request, user)
            messages.success(request, 'Registration successful! Welcome to FileShare.')
            return redirect('dashboard')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = UserRegisterForm()
    return render(request, 'register.html', {'form': form})

def user_login(request):
    """User login"""
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        if user:
            login(request, user)
            messages.success(request, f'Welcome back, {username}!')
            return redirect('dashboard')
        else:
            messages.error(request, 'Invalid username or password')
    return render(request, 'login.html')

def user_logout(request):
    """User logout"""
    logout(request)
    messages.info(request, 'You have been logged out.')
    return redirect('home')

# ============ FILE MANAGEMENT VIEWS ============

@login_required
def dashboard(request):
    """User dashboard"""
    user_files = UploadedFile.objects.filter(user=request.user).order_by('-uploaded_at')
    profile = request.user.userprofile
    
    total_downloads = user_files.aggregate(total=models.Sum('downloads'))['total'] or 0
    
    # Get recent activity stats for dashboard
    recent_activity = {}
    if user_files.exists():
        # Get total views from daily visits
        total_views = DailyVisit.objects.filter(
            file__in=user_files
        ).aggregate(total=models.Sum('view_count'))['total'] or 0
        
        recent_activity = {
            'total_views': total_views,
            'total_files': user_files.count(),
            'total_downloads': total_downloads,
        }
    
    context = {
        'files': user_files,
        'profile': profile,
        'total_files': user_files.count(),
        'total_downloads': total_downloads,
        'files_limit': 'Unlimited' if profile.is_premium else 2,
        'can_upload': profile.can_upload(),
        'recent_activity': recent_activity,
    }
    return render(request, 'dashboard.html', context)

@login_required
def upload_file(request):
    """Upload file"""
    profile = request.user.userprofile
    
    if not profile.can_upload():
        messages.error(request, 'Free tier limit reached (2 files). Delete some files or upgrade to premium!')
        return redirect('dashboard')
    
    if request.method == 'POST':
        form = FileUploadForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded_file = form.save(commit=False)
            uploaded_file.user = request.user
            uploaded_file.original_filename = uploaded_file.file.name
            
            # Check size limit
            if not profile.is_premium and uploaded_file.file.size > 50 * 1024 * 1024:
                messages.error(request, 'Free tier limited to 50MB files. Upgrade to premium for larger files!')
                return redirect('upload')
            
            uploaded_file.save()
            
            profile.files_uploaded += 1
            profile.save()
            
            messages.success(request, f'File "{uploaded_file.original_filename}" uploaded successfully!')
            return redirect('file_detail', unique_code=uploaded_file.unique_code)
    else:
        form = FileUploadForm()
    
    return render(request, 'upload.html', {'form': form, 'drive_form': DriveLinkForm()})

@login_required
def upload_from_drive(request):
    """Upload from Google Drive"""
    profile = request.user.userprofile
    
    if not profile.can_upload():
        messages.error(request, 'Upload limit reached!')
        return redirect('dashboard')
    
    if request.method == 'POST':
        form = DriveLinkForm(request.POST)
        if form.is_valid():
            drive_link = form.cleaned_data['drive_link']
            
            messages.info(request, 'Downloading from Drive...')
            
            downloaded_file = download_from_drive(drive_link)
            
            if downloaded_file and os.path.exists(downloaded_file):
                # Check file size
                file_size = os.path.getsize(downloaded_file)
                if not profile.is_premium and file_size > 50 * 1024 * 1024:
                    os.unlink(downloaded_file)
                    messages.error(request, 'File too large for free tier (max 50MB)')
                    return redirect('upload')
                
                uploaded_file = UploadedFile(
                    user=request.user,
                    is_from_drive=True,
                    drive_link=drive_link,
                    original_filename=os.path.basename(downloaded_file)
                )
                
                with open(downloaded_file, 'rb') as f:
                    uploaded_file.file.save(os.path.basename(downloaded_file), ContentFile(f.read()))
                
                uploaded_file.save()
                
                profile.files_uploaded += 1
                profile.save()
                
                # Clean up temp file
                os.unlink(downloaded_file)
                
                messages.success(request, 'File from Google Drive uploaded successfully!')
                return redirect('file_detail', unique_code=uploaded_file.unique_code)
            else:
                messages.error(request, 'Failed to download from Google Drive. Please check the link.')
    
    return redirect('upload')

@login_required
def delete_file(request, unique_code):
    """Delete uploaded file"""
    uploaded_file = get_object_or_404(UploadedFile, unique_code=unique_code, user=request.user)
    
    filename = uploaded_file.original_filename
    
    # Delete associated visit logs first
    VisitLog.objects.filter(file=uploaded_file).delete()
    DailyVisit.objects.filter(file=uploaded_file).delete()
    
    # Update profile before deleting
    profile = request.user.userprofile
    if not profile.is_premium:
        profile.files_uploaded = max(0, profile.files_uploaded - 1)
        profile.save()
    
    uploaded_file.delete()
    
    messages.success(request, f'File "{filename}" has been deleted.')
    return redirect('dashboard')

# ============ FILE VIEWING AND DOWNLOAD ============

def view_file(request, unique_code):
    """View file details"""
    uploaded_file = get_object_or_404(UploadedFile, unique_code=unique_code)
    
    # Track page view
    track_visit(request, uploaded_file, 'view', f'/file/{unique_code}/')
    
    # Get statistics for display
    stats_30days = get_visits_stats(uploaded_file, days=30)
    realtime_stats = get_realtime_stats(uploaded_file)
    hourly_stats = get_hourly_stats_today(uploaded_file)
    
    context = {
        'file': uploaded_file,
        'file_url': uploaded_file.get_file_url(),
        'serve_url': uploaded_file.get_serve_url(),
        'stats': stats_30days,
        'realtime': realtime_stats,
        'hourly_stats': hourly_stats,
    }
    
    if uploaded_file.is_zip:
        extract_path = uploaded_file.extract_zip_contents()
        if extract_path:
            context['file_tree'] = get_file_tree(extract_path)
            context['is_website'] = uploaded_file.is_html_site
    
    return render(request, 'file_detail.html', context)

def download_file(request, unique_code):
    """Download file"""
    uploaded_file = get_object_or_404(UploadedFile, unique_code=unique_code)
    
    # Track download
    track_visit(request, uploaded_file, 'download', f'/file/{unique_code}/download/')
    
    # Increment download count
    uploaded_file.downloads += 1
    uploaded_file.save()
    
    file_path = uploaded_file.file.path
    
    if os.path.exists(file_path):
        response = FileResponse(open(file_path, 'rb'), content_type='application/octet-stream')
        response['Content-Disposition'] = f'attachment; filename="{uploaded_file.original_filename}"'
        return response
    
    raise Http404("File not found")

# ============ WEBSITE SERVING ============

def serve_website(request, unique_code):
    """Serve website from zip file"""
    uploaded_file = get_object_or_404(UploadedFile, unique_code=unique_code)
    
    if not uploaded_file.is_zip:
        return redirect('download_file', unique_code=unique_code)
    
    # Track website visit
    track_visit(request, uploaded_file, 'website', f'/site/{unique_code}/')
    
    # Increment view count
    uploaded_file.downloads += 1
    uploaded_file.save()
    
    extract_path = uploaded_file.extract_zip_contents()
    
    if not extract_path or not os.path.exists(extract_path):
        messages.error(request, 'Failed to extract website contents')
        return redirect('file_detail', unique_code=unique_code)
    
    index_path = find_index_file(extract_path)
    
    if not index_path:
        messages.error(request, 'No index.html found in zip file')
        return redirect('file_detail', unique_code=unique_code)
    
    with open(index_path, 'r', encoding='utf-8', errors='ignore') as f:
        html_content = f.read()
    
    # Calculate base URL for resources
    rel_path = os.path.relpath(os.path.dirname(index_path), extract_path)
    if rel_path == '.':
        base_url = f'/site-content/{unique_code}/'
    else:
        rel_path = rel_path.replace('\\', '/')
        base_url = f'/site-content/{unique_code}/{rel_path}/'
    
    html_content = fix_html_paths(html_content, base_url)
    
    return HttpResponse(html_content)

@cache_control(max_age=3600, public=True)
def serve_site_content(request, unique_code, file_path=''):
    """Serve static files from extracted website"""
    uploaded_file = get_object_or_404(UploadedFile, unique_code=unique_code)
    
    if not uploaded_file.is_zip:
        raise Http404("Not a website archive")
    
    extract_path = uploaded_file.extract_zip_contents()
    
    if not extract_path or not os.path.exists(extract_path):
        raise Http404("Website content not found")
    
    # Security: prevent path traversal
    safe_path = os.path.normpath(file_path).lstrip('/\\')
    if '..' in safe_path.split(os.sep):
        raise Http404("Invalid path")
    
    # Try to find the file
    full_path = os.path.join(extract_path, safe_path)
    
    if not os.path.exists(full_path):
        # Try case-insensitive search
        dir_path = os.path.dirname(full_path)
        search_name = os.path.basename(full_path).lower()
        
        if os.path.exists(dir_path):
            for filename in os.listdir(dir_path):
                if filename.lower() == search_name:
                    full_path = os.path.join(dir_path, filename)
                    break
    
    if os.path.exists(full_path) and os.path.isfile(full_path):
        content_type = get_content_type(full_path)
        response = FileResponse(open(full_path, 'rb'), content_type=content_type)
        response['Cache-Control'] = 'public, max-age=3600'
        return response
    
    raise Http404(f"File not found: {file_path}")

# ============ ANALYTICS VIEWS ============

@login_required
def file_analytics(request, unique_code):
    """Detailed analytics for a specific file"""
    uploaded_file = get_object_or_404(UploadedFile, unique_code=unique_code, user=request.user)
    
    # Get stats for different periods
    stats_7days = get_visits_stats(uploaded_file, days=7)
    stats_30days = get_visits_stats(uploaded_file, days=30)
    stats_90days = get_visits_stats(uploaded_file, days=90)
    realtime = get_realtime_stats(uploaded_file)
    hourly = get_hourly_stats_today(uploaded_file)
    
    # Get recent visits
    recent_visits = uploaded_file.visits.all()[:100]
    
    context = {
        'file': uploaded_file,
        'stats_7days': stats_7days,
        'stats_30days': stats_30days,
        'stats_90days': stats_90days,
        'realtime': realtime,
        'recent_visits': recent_visits,
        'hourly_labels': hourly['labels'],
        'hourly_data': hourly['data'],
    }
    
    return render(request, 'file_analytics.html', context)

# ============ API ENDPOINTS ============

def api_file_stats(request, unique_code):
    """API endpoint for real-time stats"""
    uploaded_file = get_object_or_404(UploadedFile, unique_code=unique_code)
    
    # Check if user owns the file or file is public
    if request.user.is_authenticated and request.user == uploaded_file.user:
        realtime = get_realtime_stats(uploaded_file)
        return JsonResponse({
            'success': True,
            'data': realtime
        })
    elif not uploaded_file.is_zip:  # Allow public access for non-zip files? Adjust as needed
        realtime = get_realtime_stats(uploaded_file)
        return JsonResponse({
            'success': True,
            'data': {
                'recent_visits': realtime['recent_visits'],
                'last_updated': realtime['last_updated']
            }
        })
    
    return JsonResponse({'success': False, 'error': 'Unauthorized'}, status=401)

@login_required
def api_user_stats(request):
    """API endpoint for user's overall stats"""
    user_files = UploadedFile.objects.filter(user=request.user)
    
    total_views = DailyVisit.objects.filter(
        file__in=user_files
    ).aggregate(total=models.Sum('view_count'))['total'] or 0
    
    total_downloads = user_files.aggregate(total=models.Sum('downloads'))['total'] or 0
    
    # Get daily traffic for last 7 days
    last_7_days = timezone.now().date() - timedelta(days=7)
    daily_traffic = DailyVisit.objects.filter(
        file__in=user_files,
        date__gte=last_7_days
    ).values('date').annotate(
        views=models.Sum('view_count'),
        downloads=models.Sum('download_count')
    ).order_by('date')
    
    return JsonResponse({
        'success': True,
        'data': {
            'total_files': user_files.count(),
            'total_views': total_views,
            'total_downloads': total_downloads,
            'daily_traffic': list(daily_traffic)
        }
    })

# ============ ADMIN/UTILITY VIEWS ============

@login_required
def clear_old_logs(request):
    """Clear visit logs older than specified days (admin only)"""
    if not request.user.is_staff:
        messages.error(request, 'Admin access required')
        return redirect('dashboard')
    
    if request.method == 'POST':
        days = int(request.POST.get('days', 90))
        cutoff_date = timezone.now() - timedelta(days=days)
        
        old_logs = VisitLog.objects.filter(timestamp__lt=cutoff_date)
        count = old_logs.count()
        old_logs.delete()
        
        messages.success(request, f'Deleted {count} old visit logs (older than {days} days)')
    
    return redirect('dashboard')