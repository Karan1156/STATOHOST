from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.forms import UserCreationForm
from .models import UploadedFile

class UserRegisterForm(UserCreationForm):
    email = forms.EmailField(required=True)
    
    class Meta:
        model = User
        fields = ['username', 'email', 'password1', 'password2']
    
    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data['email']
        if commit:
            user.save()
        return user

class FileUploadForm(forms.ModelForm):
    class Meta:
        model = UploadedFile
        fields = ['file']
        widgets = {
            'file': forms.FileInput(attrs={
                'class': 'form-control',
                'accept': '.zip,.html,.jpg,.png,.pdf,.txt'
            })
        }
    
    def clean_file(self):
        file = self.cleaned_data['file']
        
        # Size limit: 50MB for free, 500MB for premium will be checked in view
        if file.size > 500 * 1024 * 1024:  # 500MB absolute max
            raise forms.ValidationError('File too large. Maximum size is 500MB.')
        
        return file

class DriveLinkForm(forms.Form):
    drive_link = forms.URLField(label='Google Drive Link', widget=forms.URLInput(attrs={
        'class': 'form-control',
        'placeholder': 'https://drive.google.com/file/d/...'
    }))
    
    def clean_drive_link(self):
        link = self.cleaned_data['drive_link']
        # Basic validation for Google Drive links
        if 'drive.google.com' not in link:
            raise forms.ValidationError('Please enter a valid Google Drive link')
        return link