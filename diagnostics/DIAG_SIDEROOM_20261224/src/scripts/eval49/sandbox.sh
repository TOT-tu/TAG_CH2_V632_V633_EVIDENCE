set -eu
work=$HOME/TAG_CH2_V649
docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp -e ROS_DOMAIN_ID=221 -v "$work/buildroot/install:/work/install:ro" -v "$PWD:/src:ro" -w /src/scripts/eval49 sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59 bash -ec '
source /opt/ros/jazzy/setup.bash
source /work/install/local_setup.bash
python3 -B -m unittest -v test_external'
