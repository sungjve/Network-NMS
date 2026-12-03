# Ansible runner for Network_NMS (2026-12-01). Kept in its own image: the host is shared with the virtualization part.
# Build: docker build -t network-nms-ansible:1 ansible
FROM python:3.12-slim
RUN pip install --no-cache-dir ansible-core==2.17.7 paramiko==3.5.1 \
 && ansible-galaxy collection install --no-cache -p /usr/share/ansible/collections \
      ansible.utils:5.1.2 ansible.netcommon:7.1.0 cisco.nxos:9.2.1 cisco.ios:9.0.3 cisco.asa:6.0.0
ENV ANSIBLE_CONFIG=/ansible/ansible.cfg HOME=/tmp
WORKDIR /ansible
COPY ansible.cfg /ansible/ansible.cfg
COPY playbooks /ansible/playbooks
