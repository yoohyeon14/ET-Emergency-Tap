import sqlite3
from datetime import datetime
import json

class ETDB:
    def __init__(self, db_path="data/et_emergency.db"):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.create_tables()
        print(f"✅ DB 연결됨: {db_path}")
    
    def create_tables(self):
        cursor = self.conn.cursor()
        
        # 실시간 응급실 현황 테이블
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS hospital_status (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hpid TEXT,
                name TEXT,
                address TEXT,
                phone TEXT,
                lat REAL,
                lon REAL,
                beds INTEGER DEFAULT 0,
                beds_total INTEGER DEFAULT 0,
                ct_available TEXT DEFAULT 'N',
                mri_available TEXT DEFAULT 'N',
                ambulance TEXT DEFAULT 'N',
                ventilator_child TEXT DEFAULT 'N',
                incubator TEXT DEFAULT 'N',
                distance INTEGER DEFAULT 0,
                severity_type TEXT DEFAULT 'emergency',
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # 트리아지 기록 테이블
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS triage_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symptom TEXT,
                level TEXT,
                reason TEXT,
                recommendation TEXT,
                department TEXT,
                lat REAL,
                lon REAL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # 검색 통계 테이블 (Superset 대시보드용)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS search_stats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                search_type TEXT,
                region_stage1 TEXT,
                region_stage2 TEXT,
                result_count INTEGER,
                user_lat REAL,
                user_lon REAL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        self.conn.commit()
        print("✅ 테이블 생성 완료")
    
    def upsert_hospital(self, hospital_data, severity_type='emergency'):
        """병원 정보 삽입 또는 업데이트"""
        cursor = self.conn.cursor()
        
        # 기존 데이터 확인
        cursor.execute('''
            SELECT id FROM hospital_status 
            WHERE name = ? AND severity_type = ?
        ''', (hospital_data.get('name', ''), severity_type))
        
        existing = cursor.fetchone()
        
        if existing:
            # 업데이트
            cursor.execute('''
                UPDATE hospital_status SET
                    address = ?,
                    phone = ?,
                    lat = ?,
                    lon = ?,
                    beds = ?,
                    ct_available = ?,
                    ambulance = ?,
                    ventilator_child = ?,
                    distance = ?,
                    updated_at = ?
                WHERE id = ?
            ''', (
                hospital_data.get('address', ''),
                hospital_data.get('phone', ''),
                hospital_data.get('lat', 0),
                hospital_data.get('lon', 0),
                int(hospital_data.get('beds', 0)),
                hospital_data.get('ct_available', 'N'),
                hospital_data.get('ambulance', 'N'),
                hospital_data.get('ventilator_child', 'N'),
                hospital_data.get('distance', 0),
                datetime.now(),
                existing['id']
            ))
        else:
            # 삽입
            cursor.execute('''
                INSERT INTO hospital_status 
                (hpid, name, address, phone, lat, lon, beds, ct_available, 
                 ambulance, ventilator_child, distance, severity_type, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                hospital_data.get('hpid', ''),
                hospital_data.get('name', hospital_data.get('kakao_name', '')),
                hospital_data.get('address', ''),
                hospital_data.get('phone', ''),
                float(hospital_data.get('lat', 0)),
                float(hospital_data.get('lon', 0)),
                int(hospital_data.get('beds', 0)),
                hospital_data.get('ct_available', 'N'),
                hospital_data.get('ambulance', 'N'),
                hospital_data.get('ventilator_child', 'N'),
                int(hospital_data.get('distance', 0)),
                severity_type,
                datetime.now()
            ))
        
        self.conn.commit()
    
    def bulk_upsert_hospitals(self, hospitals, severity_type='emergency'):
        """여러 병원 정보 일괄 저장"""
        for hospital in hospitals:
            self.upsert_hospital(hospital, severity_type)
        print(f"✅ {len(hospitals)}개 병원 정보 저장됨 (type: {severity_type})")
    
    def save_triage(self, symptom, result, lat=None, lon=None):
        """트리아지 결과 저장"""
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO triage_history 
            (symptom, level, reason, recommendation, department, lat, lon)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (
            symptom,
            result.get('level', 'YELLOW'),
            result.get('reason', ''),
            result.get('recommendation', ''),
            result.get('department'),
            lat,
            lon
        ))
        self.conn.commit()
        return cursor.lastrowid
    
    def save_search_stats(self, search_type, stage1, stage2, count, lat, lon):
        """검색 통계 저장"""
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO search_stats 
            (search_type, region_stage1, region_stage2, result_count, user_lat, user_lon)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (search_type, stage1, stage2, count, lat, lon))
        self.conn.commit()
    
    def get_hospital_status(self, severity_type=None):
        """병원 현황 조회 (Superset용)"""
        cursor = self.conn.cursor()
        
        if severity_type:
            cursor.execute('''
                SELECT * FROM hospital_status 
                WHERE severity_type = ?
                ORDER BY distance ASC
            ''', (severity_type,))
        else:
            cursor.execute('''
                SELECT * FROM hospital_status 
                ORDER BY updated_at DESC
            ''')
        
        return [dict(row) for row in cursor.fetchall()]
    
    def get_dashboard_summary(self):
        """대시보드 요약 데이터"""
        cursor = self.conn.cursor()
        
        # 총 병상 수
        cursor.execute('SELECT SUM(beds) as total_beds FROM hospital_status')
        total_beds = cursor.fetchone()['total_beds'] or 0
        
        # 병원 수
        cursor.execute('SELECT COUNT(DISTINCT name) as hospital_count FROM hospital_status')
        hospital_count = cursor.fetchone()['hospital_count'] or 0
        
        # 오늘 트리아지 건수
        cursor.execute('''
            SELECT COUNT(*) as today_triage 
            FROM triage_history 
            WHERE DATE(created_at) = DATE('now')
        ''')
        today_triage = cursor.fetchone()['today_triage'] or 0
        
        # 레벨별 통계
        cursor.execute('''
            SELECT level, COUNT(*) as count 
            FROM triage_history 
            GROUP BY level
        ''')
        level_stats = {row['level']: row['count'] for row in cursor.fetchall()}
        
        return {
            'total_beds': total_beds,
            'hospital_count': hospital_count,
            'today_triage': today_triage,
            'level_stats': level_stats
        }
    
    def close(self):
        self.conn.close()


# 테스트
if __name__ == "__main__":
    import os
    os.makedirs("data", exist_ok=True)
    
    db = ETDB()
    
    # 테스트 데이터 삽입
    test_hospital = {
        'name': '강남세브란스병원',
        'address': '서울 강남구 언주로 211',
        'phone': '02-2019-3114',
        'lat': 37.488388,
        'lon': 127.044139,
        'beds': 15,
        'ct_available': 'Y',
        'ambulance': 'Y',
        'distance': 1200
    }
    
    db.upsert_hospital(test_hospital, 'emergency')
    
    # 조회 테스트
    hospitals = db.get_hospital_status()
    print(f"\n📊 저장된 병원: {len(hospitals)}개")
    for h in hospitals:
        print(f"   - {h['name']}: 병상 {h['beds']}개")
    
    db.close()
