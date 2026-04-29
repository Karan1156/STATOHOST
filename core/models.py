import uuid
import os
import zipfile
from django.db import models
from django.contrib.auth.models import User
from django.core.files.storage import default_storage
from django.conf import settings
from pathlib import Path

class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    is_premium = models.BooleanField(default=False)
    files_uploaded = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    
    def can_upload(self):
        if self.is_premium:
            return True
        return self.files_uploaded < 2
    
    def __str__(self):
        return f"{self.user.username} - {'Premium' if self.is_premium else 'Free'}"

class UploadedFile(models.Model):
    unique_code = models.CharField(max_length=10, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='uploaded_files')
    file = models.FileField(upload_to='uploads/%Y/%m/%d/')
    original_filename = models.CharField(max_length=255)
    is_from_drive = models.BooleanField(default=False)
    drive_link = models.URLField(blank=True, null=True)
    is_zip = models.BooleanField(default=False)
    is_html_site = models.BooleanField(default=False)
    downloads = models.IntegerField(default=0)
    file_size = models.BigIntegerField(default=0)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    
    def save(self, *args, **kwargs):
        if not self.unique_code:
            self.unique_code = self.generate_unique_code()
        
        # Check if file is zip
        if self.file and self.file.name.lower().endswith('.zip'):
            self.is_zip = True
            # Quick check if it might contain HTML files
            self.is_html_site = True  # Will be properly checked after extraction
        
        # Get file size
        if self.file and not self.file_size:
            try:
                self.file_size = self.file.size
            except:
                pass
        
        super().save(*args, **kwargs)
        
        # Process zip file after save
        if self.is_zip:
            self.check_if_html_site()
    
    def generate_unique_code(self):
        """Generate unique 6-character code"""
        while True:
            code = uuid.uuid4().hex[:6].upper()
            if not UploadedFile.objects.filter(unique_code=code).exists():
                return code
    
    def check_if_html_site(self):
        """Check if zip contains HTML files"""
        extract_path = self.get_extract_path()
        if extract_path and os.path.exists(extract_path):
            # Check for HTML files
            has_html = False
            for root, dirs, files in os.walk(extract_path):
                if any(f.lower().endswith(('.html', '.htm')) for f in files):
                    has_html = True
                    break
            
            if not has_html:
                self.is_html_site = False
                self.save(update_fields=['is_html_site'])
    
    def get_extract_path(self):
        """Get path where zip is extracted"""
        if not self.is_zip:
            return None
        extract_dir = os.path.join(settings.MEDIA_ROOT, 'extracted', self.unique_code)
        return extract_dir
    
    def extract_zip_contents(self):
        """Extract zip file contents"""
        if not self.is_zip:
            return None
        
        extract_path = self.get_extract_path()
        
        # If already extracted, return path
        if os.path.exists(extract_path) and os.listdir(extract_path):
            return extract_path
        
        # Create extraction directory
        os.makedirs(extract_path, exist_ok=True)
        
        try:
            with zipfile.ZipFile(self.file.path, 'r') as zip_ref:
                # Security: prevent path traversal
                for member in zip_ref.namelist():
                    # Normalize path
                    member_path = os.path.normpath(member)
                    if member_path.startswith(('..', '/')) or '..' in member_path.split(os.sep):
                        continue
                    
                    # Extract file
                    target_path = os.path.join(extract_path, member_path)
                    if member.endswith('/'):
                        os.makedirs(target_path, exist_ok=True)
                    else:
                        os.makedirs(os.path.dirname(target_path), exist_ok=True)
                        with zip_ref.open(member) as source, open(target_path, 'wb') as target:
                            target.write(source.read())
            
            return extract_path
        except Exception as e:
            print(f"Extraction error: {e}")
            return None
    
    def get_file_url(self):
        """Get URL for viewing file details"""
        from django.urls import reverse
        return reverse('file_detail', kwargs={'unique_code': self.unique_code})
    
    def get_serve_url(self):
        """Get URL for serving website"""
        from django.urls import reverse
        return reverse('serve_website', kwargs={'unique_code': self.unique_code})
    
    def delete(self, *args, **kwargs):
        """Delete file and extracted contents"""
        # Delete extracted contents
        extract_path = self.get_extract_path()
        if extract_path and os.path.exists(extract_path):
            import shutil
            shutil.rmtree(extract_path, ignore_errors=True)
        
        # Delete actual file
        if self.file:
            try:
                self.file.delete(save=False)
            except:
                pass
        
        super().delete(*args, **kwargs)
    
    def __str__(self):
        return f"{self.original_filename} - {self.unique_code}"
    

    # Add to core/models.py

class DailyVisit(models.Model):
    """Track daily visits for each file"""
    file = models.ForeignKey(UploadedFile, on_delete=models.CASCADE, related_name='daily_visits')
    date = models.DateField(auto_now_add=True)
    view_count = models.IntegerField(default=0)
    download_count = models.IntegerField(default=0)
    unique_visitors = models.IntegerField(default=0)  # Unique IPs
    
    class Meta:
        unique_together = ['file', 'date']  # One record per file per day
        ordering = ['-date']
    
    def __str__(self):
        return f"{self.file.unique_code} - {self.date}: {self.view_count} views"

class VisitLog(models.Model):
    """Detailed log of every visit"""
    VISIT_TYPES = [
        ('view', 'Page View'),
        ('download', 'Download'),
        ('website', 'Website View'),
        ('resource', 'Resource Load'),
    ]
    
    file = models.ForeignKey(UploadedFile, on_delete=models.CASCADE, related_name='visits')
    visit_type = models.CharField(max_length=20, choices=VISIT_TYPES)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    referrer = models.URLField(blank=True, null=True)
    route = models.CharField(max_length=255)  # Which route was accessed
    timestamp = models.DateTimeField(auto_now_add=True)
    session_id = models.CharField(max_length=100, blank=True, null=True)
    
    class Meta:
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['file', 'timestamp']),
            models.Index(fields=['visit_type', 'timestamp']),
        ]
    
    def __str__(self):
        return f"{self.visit_type} - {self.file.unique_code} at {self.timestamp}"