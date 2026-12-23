set -euo pipefail
export CMAKE_BUILD_PARALLEL_LEVEL=2 MAKEFLAGS=-j2
img=sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59
test "$(docker image inspect autonomous-exploration-benchmark:jazzy-harmonic --format '{{.Id}}')" = "$img"
test "$(git -C me rev-parse HEAD)" = 326cf8a0b487c34246bb8f3326afbcd69576dc60
test "$(git -C wfd rev-parse HEAD)" = 07473294204663473fd6ae058729c4bba71b6074
for d in me wfd; do
 git -C "$d" diff -U0 HEAD |cmp - "$(dirname "$0")/$d.patch"
 test -z "$(git -C "$d" ls-files --others --exclude-standard)"
done
env|grep -E '^(CMAKE_BUILD_PARALLEL_LEVEL|MAKEFLAGS)='
docker run --rm --pull=never --network none --user "$(id -u):$(id -g)" -e HOME=/tmp -e CMAKE_BUILD_PARALLEL_LEVEL -e MAKEFLAGS -v "$PWD/me:/me:ro" -v "$PWD/wfd:/wfd:ro" -v "$PWD/buildroot:/work" -w /work "$img" bash -ec '
 set +u; source /opt/ros/jazzy/setup.bash
 env|grep -E "^(CMAKE_BUILD_PARALLEL_LEVEL|MAKEFLAGS)="
 colcon build --executor sequential --base-paths /me/explore_lite_msgs /me/explore /wfd --cmake-args -DBUILD_TESTING=OFF -DCMAKE_BUILD_TYPE=Debug
'
