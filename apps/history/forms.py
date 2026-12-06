from django import forms


class UploadForm(forms.Form):
    file = forms.FileField(label="MyTask export (.xlsx or .csv)")
    source = forms.CharField(label="Source", max_length=40, initial="MyTask",
                             help_text="Where the file came from, e.g. MyTask, old Excel register")
