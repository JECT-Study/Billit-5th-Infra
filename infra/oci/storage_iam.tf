# 비공개 버킷과 인스턴스 주체(Instance Principal) 권한, 팀원 그룹 권한.

data "oci_objectstorage_namespace" "ns" {
  compartment_id = var.tenancy_ocid
}

locals {
  buckets = {
    "ject-prod-uploads" = "운영 업로드 파일"
    "ject-dev-uploads"  = "개발 업로드 파일"
    "ject-db-backups"   = "운영 PostgreSQL 일일 백업"
    "ject-access-logs"  = "운영 서버·DB 취급자 접속 기록(1년 보관)"
    "ject-tfstate"      = "OpenTofu 상태 파일 사본(관리자만, 서버 권한 없음)"
  }
}

resource "oci_objectstorage_bucket" "b" {
  for_each       = local.buckets
  compartment_id = oci_identity_compartment.ject.id
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  name           = each.key
  access_type    = "NoPublicAccess"
  storage_tier   = "Standard"
  # 상태 파일 사본은 같은 이름으로 덮어 올리므로 이전 판을 남긴다.
  versioning    = each.key == "ject-tfstate" ? "Enabled" : "Disabled"
  freeform_tags = merge(local.tags, { purpose = each.value })
}

# 취급자 접속 기록은 팀 개인정보 내부 관리계획대로 1년 보관한다. 서버에는 삭제 권한이 없으므로 수명 주기 규칙이 지운다.
resource "oci_identity_policy" "objectstorage_lifecycle" {
  compartment_id = oci_identity_compartment.ject.id
  name           = "ject-objectstorage-lifecycle"
  description    = "Object Storage 수명 주기 규칙이 JECT 버킷의 기간이 지난 객체를 지우도록 허용"
  statements = [
    "Allow service objectstorage-${var.region} to manage object-family in compartment JECT",
  ]
  freeform_tags = local.tags
}

resource "oci_objectstorage_object_lifecycle_policy" "access_logs" {
  namespace = data.oci_objectstorage_namespace.ns.namespace
  bucket    = oci_objectstorage_bucket.b["ject-access-logs"].name
  rules {
    name        = "delete-after-365-days"
    action      = "DELETE"
    is_enabled  = true
    target      = "objects"
    time_amount = 365
    time_unit   = "DAYS"
  }
  depends_on = [oci_identity_policy.objectstorage_lifecycle]
}

# 운영 DB 백업(dump, 전체 복사본, WAL)은 개인정보 정책대로 7일 보관한다. 서버에는 삭제 권한이 없다.
resource "oci_objectstorage_object_lifecycle_policy" "db_backups" {
  namespace = data.oci_objectstorage_namespace.ns.namespace
  bucket    = oci_objectstorage_bucket.b["ject-db-backups"].name
  rules {
    name        = "delete-after-7-days"
    action      = "DELETE"
    is_enabled  = true
    target      = "objects"
    time_amount = 7
    time_unit   = "DAYS"
  }
  depends_on = [oci_identity_policy.objectstorage_lifecycle]
}

# ---- 인스턴스별 동적 그룹 ----------------------------------------------------

resource "oci_identity_dynamic_group" "vm" {
  for_each       = local.vms
  compartment_id = var.tenancy_ocid
  name           = "${each.key}-dg"
  description    = "${each.key} 인스턴스 주체"
  matching_rule  = "instance.id = '${oci_core_instance.vm[each.key].id}'"
  freeform_tags  = local.tags
}

resource "oci_identity_policy" "instances" {
  compartment_id = oci_identity_compartment.ject.id
  name           = "ject-instance-principals"
  description    = "JECT VM별 최소 Object Storage 권한"
  statements = [
    # 운영 데이터 VM: 백업 버킷에 생성·목록·읽기만. 삭제·덮어쓰기는 없어서 서버가 탈취돼도 지난 백업을 지우지 못한다(7일 보관은 수명 주기 규칙).
    "Allow dynamic-group ${oci_identity_dynamic_group.vm["ject-prod-data"].name} to read buckets in compartment JECT where target.bucket.name = 'ject-db-backups'",
    "Allow dynamic-group ${oci_identity_dynamic_group.vm["ject-prod-data"].name} to manage objects in compartment JECT where all {target.bucket.name = 'ject-db-backups', any {request.permission = 'OBJECT_CREATE', request.permission = 'OBJECT_INSPECT', request.permission = 'OBJECT_READ'}}",
    # 운영 앱 VM: 받은 WAL을 wal/ 아래에 올리기만 한다. 백업은 읽지 못한다.
    "Allow dynamic-group ${oci_identity_dynamic_group.vm["ject-prod-app"].name} to manage objects in compartment JECT where all {target.bucket.name = 'ject-db-backups', target.object.name = 'wal/*', any {request.permission = 'OBJECT_CREATE', request.permission = 'OBJECT_INSPECT'}}",
    # 운영 VM 2대: 취급자 접속 기록 버킷에 하루치 파일 생성만. 읽기·삭제·덮어쓰기는 없어서 서버가 탈취돼도 지난 기록을 지우거나 바꾸지 못한다.
    "Allow dynamic-group ${oci_identity_dynamic_group.vm["ject-prod-data"].name} to manage objects in compartment JECT where all {target.bucket.name = 'ject-access-logs', any {request.permission = 'OBJECT_CREATE', request.permission = 'OBJECT_INSPECT'}}",
    "Allow dynamic-group ${oci_identity_dynamic_group.vm["ject-prod-app"].name} to manage objects in compartment JECT where all {target.bucket.name = 'ject-access-logs', any {request.permission = 'OBJECT_CREATE', request.permission = 'OBJECT_INSPECT'}}",
    # 운영 앱 VM: 운영 업로드 버킷만
    "Allow dynamic-group ${oci_identity_dynamic_group.vm["ject-prod-app"].name} to read buckets in compartment JECT where target.bucket.name = 'ject-prod-uploads'",
    "Allow dynamic-group ${oci_identity_dynamic_group.vm["ject-prod-app"].name} to manage objects in compartment JECT where target.bucket.name = 'ject-prod-uploads'",
    # OCI 알람 상태를 읽어 Discord로 알린다(ject-oci-alarm-watch). 읽기만 준다.
    "Allow dynamic-group ${oci_identity_dynamic_group.vm["ject-prod-app"].name} to read alarms in compartment JECT",
    # 개발 VM: 개발 업로드 버킷만 (운영 버킷·백업 접근 불가)
    "Allow dynamic-group ${oci_identity_dynamic_group.vm["ject-dev-obs"].name} to read buckets in compartment JECT where target.bucket.name = 'ject-dev-uploads'",
    "Allow dynamic-group ${oci_identity_dynamic_group.vm["ject-dev-obs"].name} to manage objects in compartment JECT where target.bucket.name = 'ject-dev-uploads'",
  ]
  freeform_tags = local.tags
}

# ---- 팀원(개발자) 그룹: JECT 자원 조회 + Bastion 세션 -----------------------
# 그룹 생성과 정책은 여기서 만들고, 사람의 계정 생성·그룹 가입은 이메일을 받은 뒤
# infra/access/oci-team.md 절차로 한다. 객체(백업·업로드 파일) 내용 읽기는 주지 않는다.

resource "oci_identity_group" "developers" {
  count          = var.create_team_iam ? 1 : 0
  compartment_id = var.tenancy_ocid
  name           = "ject-developers"
  description    = "JECT 개발자: JECT Compartment 조회와 Bastion 세션만"
  freeform_tags  = local.tags
}

resource "oci_identity_policy" "developers" {
  count          = var.create_team_iam ? 1 : 0
  compartment_id = oci_identity_compartment.ject.id
  name           = "ject-developers-access"
  description    = "JECT 개발자 조회·Bastion 접근 (테넌시·개인 자원 권한 없음)"
  statements = [
    "Allow group ${oci_identity_group.developers[0].name} to read instance-family in compartment JECT",
    "Allow group ${oci_identity_group.developers[0].name} to read instance-agent-plugins in compartment JECT",
    "Allow group ${oci_identity_group.developers[0].name} to read virtual-network-family in compartment JECT",
    "Allow group ${oci_identity_group.developers[0].name} to read vnic-attachments in compartment JECT",
    "Allow group ${oci_identity_group.developers[0].name} to read volume-family in compartment JECT",
    "Allow group ${oci_identity_group.developers[0].name} to read buckets in compartment JECT",
    "Allow group ${oci_identity_group.developers[0].name} to inspect work-requests in compartment JECT",
    "Allow group ${oci_identity_group.developers[0].name} to use bastion in compartment JECT",
    # A1 + Ubuntu는 관리형 SSH 세션을 지원하지 않아(OCI Bastion 알려진 문제) 포트 포워딩 세션을 쓴다.
    # 포트 포워딩 세션에는 OS 사용자 이름이 없으므로 username 조건을 걸 수 없다. 대신 NSG가 Bastion에서
    # VM의 22번만 허용하고, deploy 계정은 CI 전용 키(환경별)만 받으므로 개발자는 deploy로 로그인할 수 없다.
    "Allow group ${oci_identity_group.developers[0].name} to manage bastion-session in compartment JECT",
  ]
  freeform_tags = local.tags
}

# ---- CI 배포 주체: 환경별로 분리 -------------------------------------------------
# 각 그룹은 자기 환경 VM을 대상으로 한 포트 포워딩 세션만 만들 수 있다(target.resource.ocid).
# 서버 쪽에서도 환경별 deploy 키만 받으므로, 다른 VM으로 터널을 열어도 로그인할 수 없다. 사용자·API 키는 저장소가 정해진 뒤
# 만들고(infra/access/ci-oci-user.md), 키는 GitHub Environment 비밀값으로만 둔다.
locals {
  ci_targets = {
    dev  = "ject-dev-obs"
    prod = "ject-prod-app"
  }
}

resource "oci_identity_group" "ci" {
  for_each       = var.create_team_iam ? local.ci_targets : {}
  compartment_id = var.tenancy_ocid
  name           = "ject-ci-${each.key}"
  description    = "JECT CI 배포(${each.key}): ${each.value}의 deploy 계정 Bastion 세션만"
  freeform_tags  = local.tags
}

resource "oci_identity_policy" "ci" {
  for_each       = var.create_team_iam ? local.ci_targets : {}
  compartment_id = oci_identity_compartment.ject.id
  name           = "ject-ci-${each.key}-deploy"
  description    = "JECT CI(${each.key}) 최소 권한"
  statements = [
    "Allow group ${oci_identity_group.ci[each.key].name} to use bastion in compartment JECT where target.bastion.name = 'jectbastion'",
    "Allow group ${oci_identity_group.ci[each.key].name} to manage bastion-session in compartment JECT where target.resource.ocid = '${oci_core_instance.vm[each.value].id}'",
    # 세션 조회(Get/List) 요청에는 target.resource.ocid가 채워지지 않아 위 조건만으로는 404가 난다. 조회만 별도로 허용한다.
    "Allow group ${oci_identity_group.ci[each.key].name} to read bastion-session in compartment JECT where target.bastion.name = 'jectbastion'",
    "Allow group ${oci_identity_group.ci[each.key].name} to read instances in compartment JECT",
    # 세션을 만들 때 Bastion이 요청자 권한으로 대상 VM의 VNIC·사설 IP를 조회한다(없으면 NotAuthorizedOrNotFound / Unknown resource).
    "Allow group ${oci_identity_group.ci[each.key].name} to read vnic-attachments in compartment JECT",
    "Allow group ${oci_identity_group.ci[each.key].name} to read virtual-network-family in compartment JECT",
    "Allow group ${oci_identity_group.ci[each.key].name} to read instance-agent-plugins in compartment JECT",
    "Allow group ${oci_identity_group.ci[each.key].name} to inspect work-requests in compartment JECT",
  ]
  freeform_tags = local.tags
}
