"""Cluster mode: the coordinator and its workers over gRPC."""

import os

# Workers start each activation with fork and exec. gRPC's fork support is only needed by
# children that go on using gRPC, and with it every fork logs a warning; turn it off before
# grpc is imported (an explicit setting in the environment wins).
os.environ.setdefault("GRPC_ENABLE_FORK_SUPPORT", "false")
