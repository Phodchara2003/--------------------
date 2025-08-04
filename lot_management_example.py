"""
ตัวอย่างการใช้งานระบบจัดการล็อต

วิธีใช้:
1. รันไฟล์นี้เพื่อทดสอบการตั้งค่าล็อต
2. แก้ไข config.json เพื่อปรับการตั้งค่า
3. ใช้ฟังก์ชันต่างๆ ในไฟล์หลักของบอท
"""

import json
import os

def show_current_config():
    """แสดงการตั้งค่าปัจจุบันใน config.json"""
    try:
        with open('config.json', 'r') as f:
            config = json.load(f)
        
        print("=== การตั้งค่าปัจจุบัน ===")
        print(f"Risk percent: {config.get('risk_percent', 1.0)}%")
        
        lot_config = config.get('lot_management', {})
        print(f"Use minimum lot: {lot_config.get('use_minimum_lot', False)}")
        print(f"Minimum lot: {lot_config.get('minimum_lot_value', 0.01)}")
        print(f"Maximum lot: {lot_config.get('maximum_lot_value', 1.0)}")
        print(f"Force crypto min lot: {lot_config.get('force_crypto_min_lot', True)}")
        
        symbol_lots = lot_config.get('symbol_specific_lots', {})
        if symbol_lots:
            print("Symbol specific lots:")
            for symbol, lot in symbol_lots.items():
                print(f"  {symbol}: {lot}")
        
    except Exception as e:
        print(f"Error reading config: {e}")

def update_lot_config(updates):
    """อัปเดตการตั้งค่าล็อตใน config.json"""
    try:
        with open('config.json', 'r') as f:
            config = json.load(f)
        
        # สร้าง lot_management ถ้าไม่มี
        if 'lot_management' not in config:
            config['lot_management'] = {}
        
        # อัปเดตการตั้งค่า
        config['lot_management'].update(updates)
        
        # บันทึกกลับ
        with open('config.json', 'w') as f:
            json.dump(config, f, indent=2)
        
        print("✅ อัปเดตการตั้งค่าเรียบร้อย")
        return True
        
    except Exception as e:
        print(f"❌ Error updating config: {e}")
        return False

def example_configurations():
    """ตัวอย่างการตั้งค่าต่างๆ"""
    
    print("\n=== ตัวอย่างการตั้งค่า ===")
    
    # ตัวอย่าง 1: ใช้ล็อตขั้นต่ำเสมอ
    print("\n1. ใช้ล็อตขั้นต่ำเสมอ (ความเสี่ยงต่ำ)")
    config1 = {
        "use_minimum_lot": True,
        "minimum_lot_value": 0.01,
        "maximum_lot_value": 1.0
    }
    print(json.dumps(config1, indent=2))
    
    # ตัวอย่าง 2: คำนวณตามความเสี่ยงแต่จำกัดช่วง
    print("\n2. คำนวณตามความเสี่ยงแต่จำกัดช่วง")
    config2 = {
        "use_minimum_lot": False,
        "minimum_lot_value": 0.01,
        "maximum_lot_value": 0.1,
        "force_crypto_min_lot": True
    }
    print(json.dumps(config2, indent=2))
    
    # ตัวอย่าง 3: กำหนดล็อตเฉพาะแต่ละ symbol
    print("\n3. กำหนดล็อตเฉพาะแต่ละ symbol")
    config3 = {
        "use_minimum_lot": False,
        "minimum_lot_value": 0.01,
        "maximum_lot_value": 1.0,
        "symbol_specific_lots": {
            "BTCUSDm": 0.01,
            "XAUUSDm": 0.05,
            "EURUSD": 0.1
        }
    }
    print(json.dumps(config3, indent=2))

def interactive_setup():
    """การตั้งค่าแบบ interactive"""
    print("\n=== การตั้งค่าล็อตแบบ Interactive ===")
    
    try:
        # ถามการตั้งค่าพื้นฐาน
        use_min = input("ต้องการใช้ล็อตขั้นต่ำเสมอไหม? (y/n): ").lower() == 'y'
        min_lot = float(input("ล็อตขั้นต่ำ (เช่น 0.01): ") or "0.01")
        max_lot = float(input("ล็อตสูงสุด (เช่น 1.0): ") or "1.0")
        force_crypto = input("บังคับใช้ล็อตขั้นต่ำสำหรับ crypto? (y/n): ").lower() == 'y'
        
        # สร้าง config
        new_config = {
            "use_minimum_lot": use_min,
            "minimum_lot_value": min_lot,
            "maximum_lot_value": max_lot,
            "force_crypto_min_lot": force_crypto,
            "symbol_specific_lots": {}
        }
        
        # ถามเพิ่มเติมเกี่ยวกับ symbol specific
        if input("ต้องการกำหนดล็อตเฉพาะ symbol ไหม? (y/n): ").lower() == 'y':
            while True:
                symbol = input("Symbol (หรือ Enter เพื่อจบ): ").strip()
                if not symbol:
                    break
                lot = float(input(f"Lot size สำหรับ {symbol}: "))
                new_config["symbol_specific_lots"][symbol] = lot
        
        # อัปเดต config
        if update_lot_config(new_config):
            print("\n✅ ตั้งค่าใหม่เรียบร้อย!")
            show_current_config()
        
    except ValueError:
        print("❌ กรุณาใส่ตัวเลขที่ถูกต้อง")
    except KeyboardInterrupt:
        print("\n❌ ยกเลิกการตั้งค่า")

if __name__ == "__main__":
    print("🔧 ระบบจัดการล็อต - Trading Bot")
    print("="*50)
    
    while True:
        print("\nเลือกการทำงาน:")
        print("1. แสดงการตั้งค่าปัจจุบัน")
        print("2. ดูตัวอย่างการตั้งค่า")
        print("3. ตั้งค่าแบบ Interactive")
        print("4. ตั้งค่าแบบรวดเร็ว - ล็อตขั้นต่ำเสมอ")
        print("5. ตั้งค่าแบบรวดเร็ว - คำนวณตามความเสี่ยง")
        print("0. ออก")
        
        choice = input("\nเลือก (0-5): ").strip()
        
        if choice == "1":
            show_current_config()
        elif choice == "2":
            example_configurations()
        elif choice == "3":
            interactive_setup()
        elif choice == "4":
            # ตั้งค่าล็อตขั้นต่ำเสมอ
            quick_config = {"use_minimum_lot": True, "minimum_lot_value": 0.01}
            if update_lot_config(quick_config):
                print("✅ ตั้งค่าล็อตขั้นต่ำเสมอเรียบร้อย")
        elif choice == "5":
            # ตั้งค่าคำนวณตามความเสี่ยง
            quick_config = {"use_minimum_lot": False, "minimum_lot_value": 0.01, "maximum_lot_value": 0.1}
            if update_lot_config(quick_config):
                print("✅ ตั้งค่าคำนวณตามความเสี่ยงเรียบร้อย")
        elif choice == "0":
            print("👋 ออกจากโปรแกรม")
            break
        else:
            print("❌ กรุณาเลือก 0-5")
