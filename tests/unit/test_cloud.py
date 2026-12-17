"""Cloud mode: the sizer, the registry of providers and sizers, and the aws provider (on moto)."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from scicumulus.cli import main
from scicumulus.cloud import (
    CloudError,
    CloudProvider,
    Machine,
    SizingRequest,
    VmRequest,
    VmSizer,
    WorkerLaunch,
    load_provider,
    load_sizer,
    provider_names,
    registry,
)
from scicumulus.cloud.base import check_cluster_name
from scicumulus.model import CloudSettings, VmType, WorkflowSpec
from tests.unit.test_scheduler import chain


def spec_with(tmp_path: Path, **cloud: Any) -> WorkflowSpec:
    spec = chain(tmp_path / "wf")
    spec.cloud = CloudSettings(**cloud) if cloud else None
    return spec


def vm(name: str, cores: int) -> VmType:
    return VmType(type=name, cores=cores, ram=4, gflops=1.0, disk_space=10.0, financial_cost=0.1)


# -- sizing -----------------------------------------------------------------------------------------
def test_the_fixed_sizer_defaults_to_two_machines_of_the_first_type(tmp_path: Path) -> None:
    sizer = load_sizer("fixed")
    assert sizer.size(SizingRequest(spec_with(tmp_path))) == [VmRequest("", 2, 1)]
    spec = spec_with(tmp_path, vm_types=[vm("t3.large", 2), vm("c7g.xlarge", 4)])
    assert sizer.size(SizingRequest(spec)) == [VmRequest("t3.large", 2, 2)]
    assert sizer.size(SizingRequest(spec, workers=3, vm_type="c7g.xlarge")) == [VmRequest("c7g.xlarge", 3, 4)]
    assert sizer.size(SizingRequest(spec, slots=8, vm_type="m7i.large")) == [VmRequest("m7i.large", 2, 8)]


def test_the_fixed_sizer_keeps_to_max_vm_amount(tmp_path: Path) -> None:
    spec = spec_with(tmp_path, limits={"max_vm_amount": 3.0})
    assert load_sizer("fixed").size(SizingRequest(spec, workers=3))[0].count == 3
    with pytest.raises(CloudError, match=r"4 machines asked for, but the file allows 3 \(max_vm_amount\)"):
        load_sizer("fixed").size(SizingRequest(spec, workers=4))


# -- registry ---------------------------------------------------------------------------------------
class OneMachine(CloudProvider):
    name = "one"

    def __init__(self, options: dict[str, str]) -> None:
        super().__init__(options)
        self.zone = self.option("zone", "here")
        self.check_options("zone")

    def start(self, launch: WorkerLaunch, plan: list[VmRequest]) -> list[Machine]:
        return [Machine("1", launch.worker_name(0), "running")]

    def machines(self, cluster: str) -> list[Machine]:
        return []

    def stop(self, cluster: str) -> list[Machine]:
        return []


class Everything(VmSizer):
    name = "everything"

    def size(self, request: SizingRequest) -> list[VmRequest]:
        return [VmRequest("big", 1, 64)]


@pytest.fixture
def plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    installed = [
        EntryPoint("one", "tests.unit.test_cloud:OneMachine", registry.PROVIDER_GROUP),
        EntryPoint("everything", "tests.unit.test_cloud:Everything", registry.SIZER_GROUP),
        EntryPoint("broken", "tests.unit.test_cloud:vm", registry.PROVIDER_GROUP),
    ]

    def entry_points(group: str, name: str | None = None) -> list[EntryPoint]:
        return [e for e in installed if e.group == group and (name is None or e.name == name)]

    monkeypatch.setattr(registry, "entry_points", entry_points)


@pytest.mark.usefixtures("plugins")
def test_providers_and_sizers_plug_in_through_entry_points(tmp_path: Path) -> None:
    assert provider_names() == ["static", "docker", "aws", "broken", "one"]
    provider = load_provider("one", {"zone": "there"})
    assert isinstance(provider, OneMachine) and provider.zone == "there"
    assert load_sizer("everything").size(SizingRequest(spec_with(tmp_path))) == [VmRequest("big", 1, 64)]
    with pytest.raises(
        CloudError, match=r"no provider named 'gcp' \(available: static, docker, aws, broken, one\)"
    ):
        load_provider("gcp", {})
    with pytest.raises(CloudError, match="provider 'broken' is not a CloudProvider"):
        load_provider("broken", {})
    with pytest.raises(CloudError, match=r"the one provider has no option region, size \(it takes: zone\)"):
        load_provider("one", {"region": "x", "size": "y"})


def test_built_in_providers_check_their_options() -> None:
    with pytest.raises(CloudError, match="needs its machines: -o hosts="):
        load_provider("static", {})
    with pytest.raises(
        CloudError, match=r"the static provider has no option image \(it takes: hosts, ssh, command\)"
    ):
        load_provider("static", {"hosts": "a", "image": "x"})


def test_cluster_names(tmp_path: Path) -> None:
    assert check_cluster_name("example_1") == "example_1"
    for bad in ("", "-x", "a b", "a/b", "x" * 64):
        with pytest.raises(CloudError, match="cluster name"):
            check_cluster_name(bad)


def test_a_launch_shares_the_workflow_and_experiment_folders(tmp_path: Path) -> None:
    spec = spec_with(tmp_path)
    launch = WorkerLaunch(spec, "c1", "host:50051", "secret")
    assert launch.shared_folders == [spec.workflow_dir.resolve()]  # exp/ is inside the workflow folder
    spec.execution.expdir = str(tmp_path / "elsewhere")
    assert launch.shared_folders == [spec.workflow_dir.resolve(), (tmp_path / "elsewhere").resolve()]
    assert launch.worker_args("scicumulus-c1-0", 4) == [
        "worker", "host:50051", "--persistent", "--slots", "4", "--name", "scicumulus-c1-0"
    ]  # fmt: skip
    assert "secret" not in " ".join(launch.worker_args("w", 1))


# -- aws, on moto -----------------------------------------------------------------------------------
@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from moto import mock_aws

    for name, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "us-east-1",
        "AWS_CONFIG_FILE": "/dev/null",
        "AWS_SHARED_CREDENTIALS_FILE": "/dev/null",
    }.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        import boto3

        yield boto3.client("ec2", region_name="us-east-1")


def an_ami(ec2: Any) -> str:
    return str(ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"])


def instances(ec2: Any, cluster: str) -> list[dict[str, Any]]:
    reply = ec2.describe_instances(Filters=[{"Name": "tag:scicumulus:cluster", "Values": [cluster]}])
    return [i for r in reply["Reservations"] for i in r["Instances"]]


def test_aws_starts_tagged_instances_that_run_a_worker(tmp_path: Path, aws: Any) -> None:
    spec = spec_with(tmp_path, image=an_ami(aws), user="ubuntu", vm_types=[vm("t3.large", 2)])
    provider = load_provider("aws", {"region": "us-east-1"})
    launch = WorkerLaunch(spec, "c1", "10.0.0.5:50051", "s3cr3t")
    started = provider.start(launch, [VmRequest("t3.large", 2, 2)])
    assert len(started) == 2 and {m.vm_type for m in started} == {"t3.large"}
    found = instances(aws, "c1")
    assert len(found) == 2
    tags = {t["Key"]: t["Value"] for t in found[0]["Tags"]}
    assert tags == {"Name": "scicumulus-c1", "scicumulus:cluster": "c1", "scicumulus:role": "worker"}
    data = aws.describe_instance_attribute(InstanceId=found[0]["InstanceId"], Attribute="userData")
    script = base64.b64decode(data["UserData"]["Value"]).decode()
    assert f"for folder in {spec.workflow_dir.resolve()}; do" in script
    assert (
        "nohup runuser -u ubuntu -- env SCICUMULUS_TOKEN=s3cr3t scicumulus worker 10.0.0.5:50051 "
        '--persistent --slots 2 \\\n    --name "scicumulus-c1-$(hostname)"'
    ) in script
    # the security group made for the cluster lets nothing in: workers only connect out
    (group,) = aws.describe_security_groups(Filters=[{"Name": "tag:scicumulus:cluster", "Values": ["c1"]}])[
        "SecurityGroups"
    ]
    assert group["GroupName"] == "scicumulus-c1" and group["IpPermissions"] == []
    assert found[0]["SecurityGroups"][0]["GroupId"] == group["GroupId"]
    assert sorted(m.id for m in provider.machines("c1")) == sorted(i["InstanceId"] for i in found)
    with pytest.raises(CloudError, match="cluster c1 has instances"):
        provider.start(launch, [VmRequest("t3.large", 1, 2)])
    stopped = provider.stop("c1")
    assert len(stopped) == 2 and provider.machines("c1") == []
    assert {i["State"]["Name"] for i in instances(aws, "c1")} == {"terminated"}
    assert (
        aws.describe_security_groups(Filters=[{"Name": "tag:scicumulus:cluster", "Values": ["c1"]}])[
            "SecurityGroups"
        ]
        == []
    )


def test_aws_uses_a_given_security_group_and_keeps_it(tmp_path: Path, aws: Any) -> None:
    group = aws.create_security_group(GroupName="mine", Description="mine")["GroupId"]
    provider = load_provider("aws", {"image": an_ami(aws), "security_group": group})
    provider.start(WorkerLaunch(spec_with(tmp_path), "c2", "h:1"), [VmRequest("t3.micro", 1, 1)])
    assert instances(aws, "c2")[0]["SecurityGroups"][0]["GroupId"] == group
    provider.stop("c2")
    assert aws.describe_security_groups(GroupIds=[group])["SecurityGroups"]


def test_aws_says_what_is_missing(tmp_path: Path, aws: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = WorkerLaunch(spec_with(tmp_path), "c3", "h:1")
    with pytest.raises(CloudError, match="no AMI: -o image=ami-"):
        load_provider("aws", {}).start(launch, [VmRequest("t3.micro", 1, 1)])
    with pytest.raises(CloudError, match="no instance type: --vm-type"):
        load_provider("aws", {"image": an_ami(aws)}).start(launch, [VmRequest("", 1, 1)])
    with pytest.raises(CloudError, match=r"describe subnet: .*InvalidSubnetID\.NotFound"):
        load_provider("aws", {"image": an_ami(aws), "subnet": "subnet-0000"}).start(
            launch, [VmRequest("t3.micro", 1, 1)]
        )
    monkeypatch.delenv("AWS_DEFAULT_REGION")
    with pytest.raises(CloudError, match="no AWS region"):
        load_provider("aws", {})


def test_the_cloud_commands_on_aws(tmp_path: Path, aws: Any) -> None:
    spec = spec_with(tmp_path)
    source = str(spec.source)
    ami = an_ami(aws)
    runner = CliRunner()
    base = ["--provider", "aws", "-o", f"image={ami}", "--cluster", "lab"]
    declined = runner.invoke(
        main, ["cloud", "up", source, *base, "--vm-type", "t3.micro", "--advertise", "10.0.0.9"], input="n\n"
    )
    assert (
        declined.exit_code == 1
        and "Start 2 x t3.micro (1 slot(s)) on aws? They cost money" in declined.output
    )
    assert instances(aws, "lab") == []
    up = runner.invoke(
        main, ["cloud", "up", source, *base, "--vm-type", "t3.micro", "--advertise", "10.0.0.9", "--yes"]
    )
    assert up.exit_code == 0, up.output
    assert "workers wait for a coordinator at 10.0.0.9:50051" in up.output
    status = runner.invoke(main, ["cloud", "status", source, *base])
    assert status.exit_code == 0 and status.output.count("scicumulus-lab") == 2
    down = runner.invoke(main, ["cloud", "down", source, *base])
    assert down.exit_code == 0 and "cluster lab: 2 machine(s) stopped" in down.output
    empty = runner.invoke(main, ["cloud", "status", source, *base])
    assert "cluster lab has no machines" in empty.output
