# Network NMS 데모 스냅샷

장비(PNETLab)가 없어도 이 프로젝트의 Grafana 화면을 그대로 열어 볼 수 있는 **읽기 전용 재현 환경**이다.
운영 서버에 쌓인 **2026-11-30 ~ 2026-12-07(UTC) 7일치** 데이터를 Docker 이미지 안에 담았다.

| 담긴 것 | 양 |
|---|---|
| 네트워크 장비 Syslog (Loki) | 477,773줄 |
| 사건 요약·AI 분석·상태 이력 (Loki `source_kind=incident_summary`) | 58,328줄 |
| Ansible 진단·자동 복구 작업 기록 (Loki `source_kind=automation`) | 1,279줄 |
| SNMP 인터페이스·CPU·메모리 수치 (InfluxDB `network-snmp`) | 약 7,557만 점 |
| Grafana 대시보드 | 6개 (개요·장비·로그·트래픽·사건·Ansible) |

## 실행

Docker와 Docker Compose v2가 있으면 된다.

```bash
curl -O https://raw.githubusercontent.com/sungjve/Network-NMS/main/demo/compose.yaml
docker compose up -d
```

브라우저에서 **http://localhost:3000** 을 연다. 로그인 없이 바로 볼 수 있다(익명 Viewer, Explore 사용 가능).
대시보드를 고쳐 보고 싶으면 `admin` / `nms-demo` 로 로그인한다. 이 계정은 데모용 공개값이다.

- 포트를 바꾸려면 `NMS_DEMO_PORT=3300 docker compose up -d`
- 끄기: `docker compose down` (이미지 안의 데이터는 그대로 남는다. 다시 올리면 처음 상태로 돌아온다)
- 이미지 3개는 풀었을 때 디스크 기준 약 3GB다(Grafana 기본 이미지가 대부분).

## 볼 만한 것

1. **NMS 1 개요**: 토폴로지 지도와 장비별 상태, 최근 주요 로그
2. **NMS 5 사건**: 로그 여러 줄을 묶은 사건 목록, 사건마다 AI가 정리한 원인 후보와 확인 명령
3. **NMS 6 Ansible**: 장애 로그를 보고 서버가 실행한 show 진단과 BPDU Guard 자동 복구 기록
4. **Explore → Loki**: `{source_kind="network"} |= "LINK"` 처럼 원본 로그를 직접 검색

대시보드 시간 범위는 스냅샷 기간으로 고정돼 있다. 오른쪽 위 시간 선택기로 좁혀 보면 된다.

## 운영 환경과 다른 점

- **장비와 연결되지 않는다.** 데이터는 스냅샷 시점에 멈춰 있고 새로 들어오지 않는다.
- 사건 묶기·AI 분석·Discord 알림·Ansible 작업기는 들어 있지 않고, 그 **결과 기록**만 볼 수 있다.
- Grafana 사건 표의 "완료하기"·"포트 승인 복구" 링크는 운영 서버의 승인 웹을 쓰기 때문에 데모에서는 뺐다(글자는 남지만 눌러도 동작하지 않는다).
- "현재 응답" 같은 타일은 "최근 15분" 대신 대시보드 시간 범위 기준으로 바꿨다. "마지막 수신 후 경과 시간"은 스냅샷 이후 시간까지 더해져 크게 나온다.
- `environment=synthetic`(합성 시험) 데이터와 다른 파트의 가상화 로그는 넣지 않았다.

## 이미지를 다시 만들 때 (운영 서버에서)

```bash
cd demo
python3 export_snapshot.py          # 최근 7일 추출 + 비밀값 검사 (운영 데이터는 읽기만 함)
./build_images.sh 2026-12-07        # 임시 Loki·InfluxDB에 적재 → 이미지 3개 빌드
./push_images.sh 2026-12-07         # GHCR 업로드 (docker login ghcr.io 먼저)
```

`export_snapshot.py`는 `.env`의 비밀값(SNMP community, 토큰, API 키, Webhook, 장비 암호)이 추출 결과에 하나라도 있으면 실패하고 멈춘다.
Grafana DB(계정 정보)는 복사하지 않는다. 대시보드는 저장소의 provisioning JSON에서 다시 만든다.
