from pathlib import Path
import pytest
from tools.github import validate_github_url
from tools.patches import safe_target
from orchestrator.routing import route_after_analysis, route_after_approval, route_after_retest

def test_github_url_validation():
    assert validate_github_url("https://github.com/acme/demo")=="https://github.com/acme/demo"
    with pytest.raises(ValueError): validate_github_url("https://evil.example/acme/demo")
    with pytest.raises(ValueError): validate_github_url("https://github.com/a/b;rm")

def test_safe_patch_path(tmp_path):
    assert safe_target(tmp_path,"src/main.py")==tmp_path/"src/main.py"
    with pytest.raises(ValueError): safe_target(tmp_path,"../outside.txt")
    with pytest.raises(ValueError): safe_target(tmp_path,"/etc/passwd")

def test_graph_routing():
    assert route_after_analysis({"findings":[]})=="finish"
    assert route_after_analysis({"findings":[{}]})=="plan"
    assert route_after_approval({"approvals":{"a":True,"b":False}})=="build"
    assert route_after_approval({"approvals":{"a":False}})=="finish"
    assert route_after_retest({"status":"regression","attempt":2})=="plan"
    assert route_after_retest({"status":"regression","attempt":3})=="finish"
