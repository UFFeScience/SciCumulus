"""EC2 instances, each running a worker started by its boot script (user data).

The AMI must have SciCumulus installed and mount the shared folders at the same paths as the
coordinator's (EFS or NFS, for example); a custom boot script can do the mounting. Instances
carry the tags ``scicumulus:cluster`` and ``scicumulus:role``. Unless an existing security
group is given, one is made per cluster with no inbound rule: workers only connect out, to the
coordinator. Credentials and the region come from the usual AWS chain (environment, profile,
instance role).
"""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any

from scicumulus.cloud.base import CloudError, CloudProvider, Machine, VmRequest, WorkerLaunch

TAG_CLUSTER = "scicumulus:cluster"
TAG_ROLE = "scicumulus:role"
ALIVE = ["pending", "running", "stopping", "stopped"]

BOOT_SCRIPT = """#!/bin/sh
# Started by 'scicumulus cloud' for cluster @CLUSTER@: a persistent worker for @COORDINATOR@.
# The AMI must have SciCumulus installed and the shared folders mounted at these paths:
for folder in @FOLDERS@; do
    [ -d "$folder" ] || { echo "SciCumulus: shared folder $folder is missing" >&2; exit 1; }
done
nohup @RUN_AS@@TOKEN@@COMMAND@ worker @COORDINATOR@ --persistent --slots @SLOTS@ \\
    --name "@NAME_PREFIX@$(hostname)" >>/var/log/scicumulus-worker.log 2>&1 </dev/null &
"""


class AwsProvider(CloudProvider):
    """Options: ``region``, ``image`` (AMI; default: the file's ``<machineTypes image>``),
    ``key_name``, ``subnet``, ``security_group`` (an existing group id), ``user``
    (default: the file's ``<machineTypes user>``), ``command`` (default ``scicumulus``) and
    ``boot_script`` (a file replacing the default; it may use @CLUSTER@, @COORDINATOR@,
    @TOKEN@, @SLOTS@, @FOLDERS@, @COMMAND@, @RUN_AS@ and @NAME_PREFIX@)."""

    name = "aws"
    costs_money = True

    def __init__(self, options: dict[str, str]) -> None:
        super().__init__(options)
        region = self.option("region")
        self.image = self.option("image")
        self.key_name = self.option("key_name")
        self.subnet = self.option("subnet")
        self.security_group = self.option("security_group")
        self.user = self.option("user")
        self.command = self.option("command", "scicumulus") or "scicumulus"
        boot = self.option("boot_script")
        self.check_options("region, image, key_name, subnet, security_group, user, command, boot_script")
        try:
            self.boot_template = Path(boot).read_text(encoding="utf-8") if boot else BOOT_SCRIPT
        except OSError as e:
            raise CloudError(f"cannot read the boot script: {e}") from e
        try:
            import boto3
            import botocore.exceptions
        except ImportError as e:  # pragma: no cover - the extra is not installed
            raise CloudError("the aws provider needs boto3: install scicumulus[aws]") from e
        self.botocore = botocore.exceptions
        try:
            self.ec2: Any = boto3.client("ec2", region_name=region)
        except self.botocore.NoRegionError as e:
            raise CloudError("no AWS region: -o region=REGION, or AWS_DEFAULT_REGION") from e

    def _call(self, what: str, method: Any, **kw: Any) -> Any:
        try:
            return method(**kw)
        except self.botocore.NoCredentialsError as e:
            raise CloudError("no AWS credentials (environment, profile or instance role)") from e
        except (self.botocore.ClientError, self.botocore.WaiterError) as e:
            raise CloudError(f"{what}: {e}") from e

    def boot_script(self, launch: WorkerLaunch, slots: int) -> str:
        cloud = launch.spec.cloud
        user = self.user or (cloud.user if cloud else None)
        values = {
            "@CLUSTER@": launch.cluster,
            "@COORDINATOR@": shlex.quote(launch.coordinator),
            # after runuser, which would drop it from the environment
            "@TOKEN@": f"env SCICUMULUS_TOKEN={shlex.quote(launch.token)} " if launch.token else "",
            "@SLOTS@": str(slots),
            "@FOLDERS@": " ".join(shlex.quote(str(f)) for f in launch.shared_folders),
            "@COMMAND@": self.command,
            "@RUN_AS@": f"runuser -u {shlex.quote(user)} -- " if user else "",
            "@NAME_PREFIX@": launch.worker_name(""),
        }
        script = self.boot_template
        for key, value in values.items():
            script = script.replace(key, value)
        return script

    def _group(self, cluster: str) -> str:
        if self.security_group:
            return self.security_group
        found = self._call(
            "describe security groups",
            self.ec2.describe_security_groups,
            Filters=[{"Name": f"tag:{TAG_CLUSTER}", "Values": [cluster]}],
        )["SecurityGroups"]
        if found:
            return str(found[0]["GroupId"])
        kw: dict[str, Any] = {}
        if self.subnet:
            subnet = self._call("describe subnet", self.ec2.describe_subnets, SubnetIds=[self.subnet])
            kw["VpcId"] = subnet["Subnets"][0]["VpcId"]
        made = self._call(
            "create security group",
            self.ec2.create_security_group,
            GroupName=f"scicumulus-{cluster}",
            Description=f"SciCumulus workers of cluster {cluster}: no inbound access",
            TagSpecifications=[
                {"ResourceType": "security-group", "Tags": [{"Key": TAG_CLUSTER, "Value": cluster}]}
            ],
            **kw,
        )
        return str(made["GroupId"])

    def start(self, launch: WorkerLaunch, plan: list[VmRequest]) -> list[Machine]:
        cloud = launch.spec.cloud
        image = self.image or (cloud.image if cloud else None)
        if not image:
            raise CloudError("no AMI: -o image=ami-..., or <machineTypes image=...> in the file")
        if any(not r.vm_type for r in plan):
            raise CloudError("no instance type: --vm-type TYPE, or a <vm type=...> in the file")
        if self.machines(launch.cluster):
            raise CloudError(f"cluster {launch.cluster} has instances: terminate them first ('cloud down')")
        group = self._group(launch.cluster)
        started = []
        for request in plan:
            kw: dict[str, Any] = {}
            if self.key_name:
                kw["KeyName"] = self.key_name
            if self.subnet:
                kw["SubnetId"] = self.subnet
            reply = self._call(
                "start instances",
                self.ec2.run_instances,
                ImageId=image,
                InstanceType=request.vm_type,
                MinCount=request.count,
                MaxCount=request.count,
                SecurityGroupIds=[group],
                UserData=self.boot_script(launch, request.slots),
                InstanceInitiatedShutdownBehavior="terminate",
                TagSpecifications=[
                    {
                        "ResourceType": "instance",
                        "Tags": [
                            {"Key": "Name", "Value": f"scicumulus-{launch.cluster}"},
                            {"Key": TAG_CLUSTER, "Value": launch.cluster},
                            {"Key": TAG_ROLE, "Value": "worker"},
                        ],
                    }
                ],
                **kw,
            )
            started += [self._machine(i) for i in reply["Instances"]]
        return started

    def _machine(self, instance: dict[str, Any]) -> Machine:
        tags = {t["Key"]: t["Value"] for t in instance.get("Tags", [])}
        return Machine(
            instance["InstanceId"],
            tags.get("Name", ""),
            instance["State"]["Name"],
            instance.get("InstanceType", ""),
            instance.get("PrivateIpAddress", ""),
        )

    def machines(self, cluster: str) -> list[Machine]:
        pages = self.ec2.get_paginator("describe_instances").paginate(
            Filters=[
                {"Name": f"tag:{TAG_CLUSTER}", "Values": [cluster]},
                {"Name": "instance-state-name", "Values": ALIVE},
            ]
        )
        try:
            return [self._machine(i) for page in pages for r in page["Reservations"] for i in r["Instances"]]
        except self.botocore.NoCredentialsError as e:
            raise CloudError("no AWS credentials (environment, profile or instance role)") from e
        except self.botocore.ClientError as e:
            raise CloudError(f"list instances: {e}") from e

    def stop(self, cluster: str) -> list[Machine]:
        """Terminate the cluster's instances, then delete the security group made for it."""
        running = self.machines(cluster)
        if running:
            ids = [m.id for m in running]
            self._call("terminate instances", self.ec2.terminate_instances, InstanceIds=ids)
            waiter = self.ec2.get_waiter("instance_terminated")
            self._call("wait for termination", waiter.wait, InstanceIds=ids, WaiterConfig={"Delay": 5})
        groups = self._call(
            "describe security groups",
            self.ec2.describe_security_groups,
            Filters=[{"Name": f"tag:{TAG_CLUSTER}", "Values": [cluster]}],
        )["SecurityGroups"]
        for group in groups:
            self._call("delete security group", self.ec2.delete_security_group, GroupId=group["GroupId"])
        return running
