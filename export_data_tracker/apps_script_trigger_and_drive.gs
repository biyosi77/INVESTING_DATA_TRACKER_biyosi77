/**
 * Google Apps Script: 관세청 수출입 트래커 강제 트리거 + Google Drive 자동 백업
 *
 * [초기 설정 3단계 — Daily GPU and Macro Trackers 프로젝트 기준]
 * 1. 왼쪽 '파일' 옆 '+' → '스크립트' 클릭 → 이름 `trade_tracker` 생성 후 이 코드 전체 붙여넣기
 *    (이미 스크립트 속성에 등록된 `GITHUB_TOKEN`을 자동으로 재사용하므로 토큰 추가 설정 불필요!)
 * 2. 아래 `DRIVE_FOLDER_ID`에 저장할 Google Drive 폴더 ID 입력
 *    (구글 드라이브 폴더 URL `https://drive.google.com/drive/folders/<여기부분>` 복사)
 * 3. 트리거(시계 아이콘) 등록:
 *    - `triggerTradeTrackerIfDue`: 시간 기반 → 일일 타이머 → 오전 9시~10시 (KST 1·11·16·21일 자동 실행)
 *    - `syncTradeFilesToDriveIfDue`: 시간 기반 → 일일 타이머 → 오전 10시~11시 (Actions 완료 후 드라이브 자동 저장)
 */

const TRADE_CONFIG = {
  OWNER: 'biyosi77',
  REPO: 'INVESTING_DATA_TRACKER_biyosi77',
  WORKFLOW_FILE: 'trade_tracker.yml',
  BRANCH: 'main',
  DATA_SUBDIR: 'export_data_tracker/data',
  DUE_DAYS: [1, 11, 16, 21],
  DRIVE_FOLDER_ID: '1JM-6d33jjQt9f8IVTZzFClGlF3Q1In8E',
  FILES_TO_SYNC: ['trade_databook.xlsx', 'trade_db.csv', 'trade_country_db.csv', 'trade_regional_db.csv'],
  ARCHIVE_MONTHLY_ON_DAY_16: true,
};

const XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const CSV_MIME = 'text/csv';

function getGithubToken_() {
  const props = PropertiesService.getScriptProperties();
  const pat = props.getProperty('GITHUB_TOKEN') || props.getProperty('GITHUB_PAT');
  if (!pat) {
    throw new Error('프로젝트 설정의 스크립트 속성에 GITHUB_TOKEN (또는 GITHUB_PAT)을 저장하세요.');
  }
  return pat.trim();
}

function getKstDateParts_() {
  const now = new Date();
  return {
    month: Number(Utilities.formatDate(now, 'Asia/Seoul', 'M')),
    day: Number(Utilities.formatDate(now, 'Asia/Seoul', 'd')),
    ym: Utilities.formatDate(now, 'Asia/Seoul', 'yyyy-MM'),
    ymd: Utilities.formatDate(now, 'Asia/Seoul', 'yyyy-MM-dd'),
  };
}

function getSnapshotTag_(day, month) {
  const prevMonth = month === 1 ? 12 : month - 1;
  if (day === 1) return '01일_' + prevMonth + '월 잠정';
  if (day === 11) return '11일_' + month + '월 10D 잠정';
  if (day === 16) return '16일_' + prevMonth + '월 확정';
  if (day === 21) return '21일_' + month + '월 20D 잠정';
  return '수동스냅샷';
}

/**
 * 매월 1일, 11일, 16일, 21일에만 GitHub Actions workflow_dispatch 호출
 */
function triggerTradeTrackerIfDue() {
  const { day } = getKstDateParts_();
  if (!TRADE_CONFIG.DUE_DAYS.includes(day)) {
    Logger.log('오늘은 관세청 수집일(1/11/16/21일)이 아니므로 스킵합니다. (day=' + day + ')');
    return;
  }
  triggerTradeTrackerNow();
}

/**
 * 즉시 1회 테스트 실행용 (수동 실행)
 */
function triggerTradeTrackerNow() {
  const pat = getGithubToken_();
  const url =
    'https://api.github.com/repos/' +
    TRADE_CONFIG.OWNER +
    '/' +
    TRADE_CONFIG.REPO +
    '/actions/workflows/' +
    TRADE_CONFIG.WORKFLOW_FILE +
    '/dispatches';

  const res = UrlFetchApp.fetch(url, {
    method: 'post',
    contentType: 'application/json',
    headers: {
      Authorization: 'Bearer ' + pat,
      Accept: 'application/vnd.github+json',
    },
    payload: JSON.stringify({ ref: TRADE_CONFIG.BRANCH }),
    muteHttpExceptions: true,
  });

  const code = res.getResponseCode();
  if (code < 200 || code >= 300) {
    throw new Error('GitHub workflow_dispatch 실패 (' + code + '): ' + res.getContentText());
  }
  Logger.log('GitHub Actions 트리거 성공: ' + TRADE_CONFIG.WORKFLOW_FILE + ' (HTTP ' + code + ')');
}

/**
 * 매월 1·11·16·21일에 GitHub 최신 데이터북/CSV를 구글 드라이브 폴더로 동기화
 */
function syncTradeFilesToDriveIfDue() {
  const { day } = getKstDateParts_();
  if (!TRADE_CONFIG.DUE_DAYS.includes(day)) {
    Logger.log('오늘은 드라이브 동기화일이 아니므로 스킵합니다. (day=' + day + ')');
    return;
  }
  syncTradeFilesToDrive();
}

/**
 * 즉시 Google Drive 동기화 실행 (최초 테스트용)
 */
function syncTradeFilesToDrive() {
  if (!TRADE_CONFIG.DRIVE_FOLDER_ID || TRADE_CONFIG.DRIVE_FOLDER_ID.indexOf('여기에_') === 0) {
    throw new Error('TRADE_CONFIG.DRIVE_FOLDER_ID에 실제 Google Drive 폴더 ID를 입력해 주세요.');
  }

  const folder = DriveApp.getFolderById(TRADE_CONFIG.DRIVE_FOLDER_ID);
  const props = PropertiesService.getScriptProperties();
  const pat = props.getProperty('GITHUB_TOKEN') || props.getProperty('GITHUB_PAT');
  const fetchOpts = { muteHttpExceptions: true };
  if (pat) {
    fetchOpts.headers = { Authorization: 'Bearer ' + pat.trim() };
  }

  let databookBytes = null;
  TRADE_CONFIG.FILES_TO_SYNC.forEach(function (fileName) {
    const rawUrl =
      'https://raw.githubusercontent.com/' +
      TRADE_CONFIG.OWNER +
      '/' +
      TRADE_CONFIG.REPO +
      '/' +
      TRADE_CONFIG.BRANCH +
      '/' +
      TRADE_CONFIG.DATA_SUBDIR +
      '/' +
      fileName;

    const res = UrlFetchApp.fetch(rawUrl, fetchOpts);
    const code = res.getResponseCode();
    if (code !== 200) {
      throw new Error('GitHub 파일 다운로드 실패 (' + fileName + ', HTTP ' + code + ')');
    }

    const bytes = res.getContent();
    if (!bytes || bytes.length === 0) {
      throw new Error('다운로드된 파일 크기가 0바이트입니다: ' + fileName);
    }

    const mimeType = fileName.endsWith('.xlsx') ? XLSX_MIME : CSV_MIME;
    if (fileName === 'trade_databook.xlsx') {
      databookBytes = bytes;
    }
    const blob = Utilities.newBlob(bytes, mimeType, fileName);
    const saved = upsertDriveFile_(folder, fileName, blob);
    Logger.log('저장 완료: ' + saved.getName() + ' (' + saved.getSize() + ' bytes)');
  });

  // 회차별 날짜·구분 네이밍으로 archive 하위 폴더에 스냅샷 자동 보관
  if (TRADE_CONFIG.ARCHIVE_MONTHLY_ON_DAY_16 && databookBytes) {
    const { month, day, ymd } = getKstDateParts_();
    const tag = getSnapshotTag_(day, month);
    const archiveFolder = getOrCreateSubfolder_(folder, 'archive');
    const archiveName = 'trade_databook_' + ymd + '_' + tag + '.xlsx';
    const archiveBlob = Utilities.newBlob(databookBytes, XLSX_MIME, archiveName);
    const savedArc = upsertDriveFile_(archiveFolder, archiveName, archiveBlob);
    Logger.log('아카이브 저장 완료: archive/' + savedArc.getName() + ' (' + savedArc.getSize() + ' bytes)');
  }

  Logger.log('Google Drive 동기화 완료 (' + TRADE_CONFIG.FILES_TO_SYNC.length + '개 파일)');
}

function upsertDriveFile_(folder, fileName, blob) {
  const existing = folder.getFilesByName(fileName);
  while (existing.hasNext()) {
    existing.next().setTrashed(true);
  }
  return folder.createFile(blob);
}

function getOrCreateSubfolder_(parentFolder, name) {
  const iter = parentFolder.getFoldersByName(name);
  return iter.hasNext() ? iter.next() : parentFolder.createFolder(name);
}
