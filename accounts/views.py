from django.core import signing
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .forms import CodeForm, LoginForm


def invalid_stage(request):
    form = LoginForm(data={})
    form.fields["mobile"].error_messages["required"] = (
        "اطلاعات فرم معتبر نیست. شماره همراه را دوباره وارد کنید."
    )
    return render(request, "accounts/login.html", {"form": form}, status=400)


@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def login(request):
    if request.method != "POST":
        return render(request, "accounts/login.html", {"form": LoginForm()})

    data = request.POST
    fields = set(data) - {"csrfmiddlewaretoken"}
    if any(len(data.getlist(key)) != 1 for key in fields):
        return invalid_stage(request)

    # The signature protects the displayed number only. It proves no ownership.
    signer = signing.Signer(salt="accounts.mobile-entry")
    if fields <= {"mobile"}:
        form = LoginForm(data)
        if not form.is_valid():
            return render(request, "accounts/login.html", {"form": form})
        mobile = form.cleaned_data["mobile"]
        code_form = CodeForm()
    else:
        action = data.get("stage")
        if action not in ("verify", "edit") or not fields <= {"stage", "number", "code"}:
            return invalid_stage(request)
        try:
            number = signer.unsign(data.get("number", ""))
        except signing.BadSignature:
            return invalid_stage(request)
        form = LoginForm({"mobile": number})
        if not form.is_valid():
            return invalid_stage(request)
        mobile = form.cleaned_data["mobile"]
        if action == "edit":
            return render(request, "accounts/login.html", {"form": LoginForm(initial={"mobile": mobile})})
        code_form = CodeForm(data)

    return render(request, "accounts/verify.html", {
        "mobile": mobile,
        "number": signer.sign(mobile),
        "form": code_form,
        "valid": code_form.is_valid(),
    })
