import os
import re
import requests
import uuid
import json
from django.conf import settings
from urllib.parse import urlparse, unquote
from datetime import datetime, timedelta
from collections import defaultdict
from django.utils import timezone
from django.db import models

def download_from_drive(drive_link):
    """Download file from Google Drive"""
    try:
        # Extract file ID from various Google Drive URL formats
        file_id = None
        
        # Pattern 1: /file/d/{file_id}/view
        match = re.search(r'/file/d/([a-zA-Z0-9_-]+)', drive_link)
        if match:
            file_id = match.group(1)
        
        # Pattern 2: open?id={file_id}
        if not file_id:
            match = re.search(r'[?&]id=([a-zA-Z0-9_-]+)', drive_link)
            if match:
                file_id = match.group(1)
        
        # Pattern 3: uc?id={file_id}&export=download
        if not file_id:
            match = re.search(r'id=([a-zA-Z0-9_-]+)', drive_link)
            if match:
                file_id = match.group(1)
        
        if not file_id:
            return None
        
        # Download file using requests
        download_url = f"https://drive.google.com/uc?export=download&id={file_id}"
        
        # Create temp directory if it doesn't exist
        temp_dir = os.path.join(settings.MEDIA_ROOT, 'temp')
        os.makedirs(temp_dir, exist_ok=True)
        
        # Generate temp filename
        temp_filename = os.path.join(temp_dir, f"drive_{uuid.uuid4().hex}")
        
        # Download with session to handle large files
        session = requests.Session()
        response = session.get(download_url, stream=True)
        
        # Handle confirmation token for large files
        if 'confirm' in response.text:
            # Extract confirmation token
            confirm_match = re.search(r'confirm=([^&]+)', response.text)
            if confirm_match:
                confirm_token = confirm_match.group(1)
                download_url += f"&confirm={confirm_token}"
                response = session.get(download_url, stream=True)
        
        # Save file
        with open(temp_filename, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
        
        return temp_filename
    
    except Exception as e:
        print(f"Drive download error: {e}")
        return None

def get_file_tree(directory_path):
    """Get file tree structure as list for display"""
    file_tree = []
    
    if not os.path.exists(directory_path):
        return file_tree
    
    for root, dirs, files in os.walk(directory_path):
        # Get relative path
        rel_path = os.path.relpath(root, directory_path)
        if rel_path == '.':
            current_path = ''
        else:
            current_path = rel_path.replace('\\', '/')
        
        for file in sorted(files):
            file_info = {
                'name': file,
                'path': os.path.join(current_path, file).replace('\\', '/') if current_path else file,
                'is_dir': False,
                'size': os.path.getsize(os.path.join(root, file))
            }
            file_tree.append(file_info)
        
        for dir_name in sorted(dirs):
            dir_info = {
                'name': dir_name,
                'path': os.path.join(current_path, dir_name).replace('\\', '/') if current_path else dir_name,
                'is_dir': True,
                'size': 0
            }
            file_tree.append(dir_info)
    
    return file_tree

# ============ VISIT TRACKING UTILITIES ============

def track_visit(request, file_obj, visit_type, route):
    """Track a visit with detailed information"""
    from .models import VisitLog, DailyVisit
    
    # Get or create daily visit record
    today = timezone.now().date()
    daily_visit, created = DailyVisit.objects.get_or_create(
        file=file_obj,
        date=today,
        defaults={
            'view_count': 0,
            'download_count': 0,
            'unique_visitors': 0
        }
    )
    
    # Update counts based on visit type
    if visit_type == 'view':
        daily_visit.view_count += 1
    elif visit_type == 'download':
        daily_visit.download_count += 1
    elif visit_type == 'website':
        daily_visit.view_count += 1
    
    # Track unique visitors by IP (simplified)
    ip = get_client_ip(request)
    if ip and not has_visited_today(file_obj, ip, today):
        daily_visit.unique_visitors += 1
    
    daily_visit.save()
    
    # Create detailed log
    VisitLog.objects.create(
        file=file_obj,
        visit_type=visit_type,
        ip_address=ip,
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
        referrer=request.META.get('HTTP_REFERER', ''),
        route=route,
        session_id=request.session.session_key
    )
    
    return daily_visit

def get_client_ip(request):
    """Get client IP address from request"""
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0]
    else:
        ip = request.META.get('REMOTE_ADDR')
    return ip

def has_visited_today(file_obj, ip, date):
    """Check if IP has visited this file today"""
    from .models import VisitLog
    return VisitLog.objects.filter(
        file=file_obj,
        ip_address=ip,
        timestamp__date=date
    ).exists()

def get_visits_stats(file_obj, days=30):
    """Get visit statistics for last N days"""
    from .models import DailyVisit, VisitLog
    
    start_date = timezone.now().date() - timedelta(days=days)
    
    daily_stats = DailyVisit.objects.filter(
        file=file_obj,
        date__gte=start_date
    ).order_by('date')
    
    # Prepare data for charts
    labels = [stat.date.strftime('%Y-%m-%d') for stat in daily_stats]
    views = [stat.view_count for stat in daily_stats]
    downloads = [stat.download_count for stat in daily_stats]
    visitors = [stat.unique_visitors for stat in daily_stats]
    
    # Get top referrers
    top_referrers = VisitLog.objects.filter(
        file=file_obj,
        referrer__isnull=False
    ).exclude(referrer='').values('referrer').annotate(
        count=models.Count('id')
    ).order_by('-count')[:10]
    
    # Get visit type breakdown
    type_breakdown = VisitLog.objects.filter(
        file=file_obj
    ).values('visit_type').annotate(
        count=models.Count('id')
    )
    
    # Get unique IPs count
    unique_ips_count = VisitLog.objects.filter(
        file=file_obj
    ).values('ip_address').distinct().count()
    
    return {
        'labels': labels,
        'views': views,
        'downloads': downloads,
        'visitors': visitors,
        'total_views': sum(views),
        'total_downloads': sum(downloads),
        'total_visitors': unique_ips_count,
        'top_referrers': list(top_referrers),
        'type_breakdown': list(type_breakdown),
        'last_7_days': {
            'views': sum(views[-7:]) if len(views) >= 7 else sum(views),
            'downloads': sum(downloads[-7:]) if len(downloads) >= 7 else sum(downloads),
            'visitors': sum(visitors[-7:]) if len(visitors) >= 7 else sum(visitors)
        }
    }

def get_realtime_stats(file_obj):
    """Get real-time stats for last hour"""
    from .models import VisitLog
    
    last_hour = timezone.now() - timedelta(hours=1)
    
    recent_visits = VisitLog.objects.filter(
        file=file_obj,
        timestamp__gte=last_hour
    ).count()
    
    unique_ips = VisitLog.objects.filter(
        file=file_obj,
        timestamp__gte=last_hour
    ).values('ip_address').distinct().count()
    
    by_type = VisitLog.objects.filter(
        file=file_obj,
        timestamp__gte=last_hour
    ).values('visit_type').annotate(
        count=models.Count('id')
    )
    
    return {
        'recent_visits': recent_visits,
        'unique_visitors': unique_ips,
        'by_type': list(by_type),
        'last_updated': timezone.now()
    }

def get_hourly_stats_today(file_obj):
    """Get hourly breakdown for today"""
    from .models import VisitLog
    
    today = timezone.now().date()
    hourly_stats = defaultdict(int)
    
    today_visits = VisitLog.objects.filter(
        file=file_obj,
        timestamp__date=today
    )
    
    for visit in today_visits:
        hour = visit.timestamp.hour
        hourly_stats[hour] += 1
    
    hours = list(range(24))
    hourly_counts = [hourly_stats.get(h, 0) for h in hours]
    
    return {
        'labels': hours,
        'data': hourly_counts
    }