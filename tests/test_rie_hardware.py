from project_invest.rie import hardware as hw


def test_nested_limits_with_busy_parent(tmp_path):
    child = tmp_path / "task"
    child.mkdir()
    record = tmp_path / "membership"
    record.write_text("0::/task")
    (child / "cpu.max").write_text("max 100000")
    (tmp_path / "cpu.max").write_text("150000 100000")
    (tmp_path / "memory.max").write_text("4000000")
    (tmp_path / "memory.current").write_text("3900000")
    (child / "memory.max").write_text("3000000")
    assert hw.cgroup_limits(tmp_path, record) == (1.5, 3000000, 100000)
    (tmp_path / "memory.current").write_text("4100000")
    assert hw.cgroup_limits(tmp_path, record)[2] == 0


def test_scheduler_limits_are_upper_bounds():
    result = hw.limits({"SLURM_CPUS_PER_TASK": "3", "SLURM_MEM_PER_CPU": "512",
                        "SLURM_MEM_PER_NODE": "4096"}, 5, 8*1024**3, (2, None, None))
    assert result["cpu_upper_bound"] == 2
    assert result["ram_ceiling_bytes"] == 1536*hw.MIB
    assert hw.limits({}, 2, 300, (None, None, None))["ram_ceiling_bytes"] is None


def test_hidden_devices_and_no_secret_or_host_disclosure(monkeypatch, tmp_path):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "-1")
    monkeypatch.setenv("SLURM_JOB_ID", "private-job-info")
    monkeypatch.setenv("API_TOKEN", "private-token")
    data = hw.discover(tmp_path)
    assert data["scheduler"]["job"] == "slurm"
    assert data["gpu"]["state"] == "masked"
    assert "private-" not in str(data)
    assert data["policy"]["deployment_authorized"] is False
    assert data["storage"]["quota_remaining_bytes"] is None
