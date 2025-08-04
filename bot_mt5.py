import time
import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import json
import csv
import os

# --- ฟังก์ชัน Indicator ---
def EMA(series, period):
    return series.ewm(span=period, adjust=False).mean()

def RSI(series, period=14):
    delta = series.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / loss
    return 100 - (100 / (1 + rs))

def BollingerBands(series, period=20, num_std=2):
    ma = series.rolling(window=period).mean()
    std = series.rolling(window=period).std()
    upper = ma + num_std * std
    lower = ma - num_std * std
    return upper, lower

def MACD(series, fast=12, slow=26, signal=9):
    ema_fast = EMA(series, fast)
    ema_slow = EMA(series, slow)
    macd = ema_fast - ema_slow
    signal_line = EMA(macd, signal)
    return macd, signal_line

def ATR(df, period=14):
    high_low = df['high'] - df['low']
    high_close = np.abs(df['high'] - df['close'].shift())
    low_close = np.abs(df['low'] - df['close'].shift())
    ranges = pd.concat([high_low, high_close, low_close], axis=1)
    true_range = np.max(ranges, axis=1)
    return true_range.rolling(window=period).mean()

def is_pinbar(open_, high, low, close):
    body = abs(close - open_)
    range_ = high - low
    upper_wick = high - max(open_, close)
    lower_wick = min(open_, close) - low
    return (body < range_ * 0.3) and (upper_wick > body * 2 or lower_wick > body * 2)

def detect_trend(df, lookback=5, threshold=0.7):
    highs = df['high'][-lookback:]
    lows = df['low'][-lookback:]
    down_count = sum((highs.iloc[i] < highs.iloc[i-1]) and (lows.iloc[i] < lows.iloc[i-1]) for i in range(1, lookback))
    up_count = sum((highs.iloc[i] > highs.iloc[i-1]) and (lows.iloc[i] > lows.iloc[i-1]) for i in range(1, lookback))
    if down_count >= (lookback-1) * threshold:
        return 'down'
    elif up_count >= (lookback-1) * threshold:
        return 'up'
    else:
        return 'sideway'

def is_pullback(df, trend, pullback_ratio=0.5):
    if trend == 'up':
        last_hl = df['low'].iloc[-2]
        last_hh = df['high'].iloc[-2]
        pullback_level = last_hl + (last_hh - last_hl) * pullback_ratio
        return df['close'].iloc[-1] <= pullback_level
    elif trend == 'down':
        last_lh = df['high'].iloc[-2]
        last_ll = df['low'].iloc[-2]
        pullback_level = last_lh - (last_lh - last_ll) * pullback_ratio
        return df['close'].iloc[-1] >= pullback_level
    return False

def find_swing_low(df, lookback=5):
    lows = df['low'][-lookback-1:-1]
    return lows.min()

def find_swing_high(df, lookback=5):
    highs = df['high'][-lookback-1:-1]
    return highs.max()

# --- โหลด config ---
with open('config.json', 'r') as f:
    config = json.load(f)

account = config['account']
password = config['password']
server = config['server']
risk_percent = config['risk_percent']
tp_pips = config['tp_pips']
sl_pips = config['sl_pips']
trailing_stop_pips = config['trailing_stop_pips']
max_drawdown_percent = config['max_drawdown_percent']
max_open_trades = config['max_open_trades']

symbols = config['symbols']

# --- การตั้งค่าการจัดการกำไร ---
profit_config = config.get('profit_management', {})
PROFIT_MANAGEMENT_ENABLED = profit_config.get('enabled', True)
MIN_PROFIT_PIPS = profit_config.get('min_profit_pips', 5)
TARGET_PROFIT_RATIO = profit_config.get('target_profit_ratio', 0.7)  # 70% ของเป้าหมาย
MAX_PROFIT_THRESHOLD = profit_config.get('max_profit_threshold', 15)  # ปิดทันทีถ้ากำไรเกิน 15 pips
QUICK_PROFIT_THRESHOLD = profit_config.get('quick_profit_threshold', 10)  # เริ่มพิจารณาปิดที่ 10 pips

# --- การตั้งค่าการจัดการล็อต ---
lot_config = config.get('lot_management', {})
USE_MINIMUM_LOT = lot_config.get('use_minimum_lot', False)
MINIMUM_LOT_VALUE = lot_config.get('minimum_lot_value', 0.01)
MAXIMUM_LOT_VALUE = lot_config.get('maximum_lot_value', 1.0)
FORCE_CRYPTO_MIN_LOT = lot_config.get('force_crypto_min_lot', True)
SYMBOL_SPECIFIC_LOTS = lot_config.get('symbol_specific_lots', {})

# --- การตั้งค่าระบบแก้ไม้ ---
hedge_config = config.get('hedge_management', {})
HEDGE_ENABLED = hedge_config.get('enabled', True)
HEDGE_LOSS_THRESHOLD = hedge_config.get('loss_threshold_pips', 20)  # เปลี่ยนเป็น 20
HEDGE_LOT_MULTIPLIER = hedge_config.get('lot_multiplier', 1.0)  # แก้ไขชื่อตัวแปร
HEDGE_MAX_LEVELS = hedge_config.get('max_levels', 5)
HEDGE_BREAK_EVEN_ENABLED = hedge_config.get('break_even_enabled', False)

# --- ฟังก์ชันคำนวณล็อตตามความเสี่ยง ---
def calc_lot(sl_pips, symbol):
    """
    คำนวณขนาดล็อตตามความเสี่ยงและการตั้งค่า
    รองรับการกำหนดล็อตขั้นต่ำและสูงสุด
    """
    # ถ้าตั้งค่าให้ใช้ล็อตขั้นต่ำเสมอ
    if USE_MINIMUM_LOT:
        return MINIMUM_LOT_VALUE
    
    # ถ้ามีการตั้งค่าล็อตสำหรับ symbol นี้เฉพาะ
    if symbol in SYMBOL_SPECIFIC_LOTS:
        return SYMBOL_SPECIFIC_LOTS[symbol]
    
    # ถ้าเป็น crypto และตั้งค่าให้ใช้ min lot
    if FORCE_CRYPTO_MIN_LOT and ('BTC' in symbol or 'CRYPTO' in symbol or 'ETH' in symbol):
        symbol_info = mt5.symbol_info(symbol)
        if symbol_info:
            return max(symbol_info.volume_min, MINIMUM_LOT_VALUE)
        return MINIMUM_LOT_VALUE
    
    # คำนวณตามความเสี่ยงปกติ
    try:
        acc_info = mt5.account_info()
        if not acc_info:
            print("ไม่สามารถดึงข้อมูลบัญชีได้ ใช้ล็อตขั้นต่ำ")
            return MINIMUM_LOT_VALUE
            
        balance = acc_info.balance
        risk_money = balance * risk_percent / 100
        
        symbol_info = mt5.symbol_info(symbol)
        if not symbol_info:
            print(f"ไม่สามารถดึงข้อมูล symbol {symbol} ได้ ใช้ล็อตขั้นต่ำ")
            return MINIMUM_LOT_VALUE
            
        tick_value = symbol_info.trade_tick_value
        tick_size = symbol_info.trade_tick_size
        contract_size = symbol_info.trade_contract_size
        min_lot = symbol_info.volume_min
        lot_step = symbol_info.volume_step
        
        # คำนวณล็อตตามความเสี่ยง
        sl_price = sl_pips * symbol_info.point
        if sl_price == 0:
            print("SL price เป็น 0 ใช้ล็อตขั้นต่ำ")
            return max(min_lot, MINIMUM_LOT_VALUE)
            
        lot = risk_money / (sl_price * contract_size / tick_size * tick_value)
        
        # ปรับล็อตให้อยู่ในช่วงที่กำหนด
        lot = max(min_lot, lot)  # ไม่ต่ำกว่า min_lot ของ broker
        lot = max(MINIMUM_LOT_VALUE, lot)  # ไม่ต่ำกว่าที่เราตั้งไว้
        lot = min(MAXIMUM_LOT_VALUE, lot)  # ไม่เกินที่เราตั้งไว้
        
        # ปรับให้เป็นขั้นตอนที่ broker อนุญาต
        lot = round(lot / lot_step) * lot_step
        
        print(f"📊 Lot calculation for {symbol}: Risk {risk_percent}% = ${risk_money:.2f}, SL {sl_pips} pips, Calculated lot: {lot}")
        return lot
        
    except Exception as e:
        print(f"❌ Error calculating lot for {symbol}: {e}")
        return max(MINIMUM_LOT_VALUE, mt5.symbol_info(symbol).volume_min if mt5.symbol_info(symbol) else MINIMUM_LOT_VALUE)

# --- ฟังก์ชันเช็ค Drawdown ---
def check_drawdown():
    acc_info = mt5.account_info()
    balance = acc_info.balance
    equity = acc_info.equity
    if equity <= balance * (max_drawdown_percent / 100):
        print(f"Drawdown เกิน {max_drawdown_percent}% ปิดออเดอร์ทั้งหมดและหยุดบอท!")
        close_all_positions()
        mt5.shutdown()
        exit()

# --- ฟังก์ชันปิดออเดอร์ทั้งหมด ---
def close_all_positions():
    for symbol in symbols:
        positions = mt5.positions_get(symbol=symbol)
        if positions:
            for pos in positions:
                order_type = mt5.ORDER_TYPE_SELL if pos.type == mt5.POSITION_TYPE_BUY else mt5.ORDER_TYPE_BUY
                price = mt5.symbol_info_tick(symbol).bid if order_type == mt5.ORDER_TYPE_BUY else mt5.symbol_info_tick(symbol).ask
                close_request = {
                    "action": mt5.TRADE_ACTION_DEAL,
                    "symbol": symbol,
                    "volume": pos.volume,
                    "type": order_type,
                    "position": pos.ticket,
                    "price": price,
                    "deviation": 10,
                    "magic": 123456,
                    "comment": "close by drawdown",
                    "type_time": mt5.ORDER_TIME_GTC,
                    "type_filling": mt5.ORDER_FILLING_IOC,
                }
                mt5.order_send(close_request)

# --- ฟังก์ชัน Trailing Stop ---
def trailing_stop(symbol):
    positions = mt5.positions_get(symbol=symbol)
    if positions:
        for pos in positions:
            symbol_info = mt5.symbol_info(symbol)
            point = symbol_info.point
            trailing_pips = trailing_stop_pips
            trigger_ratio = 0.6  # 70% ของระยะ TP
            if pos.type == mt5.POSITION_TYPE_BUY:
                price = mt5.symbol_info_tick(symbol).bid
                tp_distance = pos.tp - pos.price_open
                trigger_price = pos.price_open + tp_distance * trigger_ratio
                if price >= trigger_price:
                    new_sl = price - trailing_pips * point
                    if pos.sl is None or (price - pos.price_open) / point > trailing_pips and (pos.sl is None or new_sl > pos.sl):
                        modify_request = {
                            "action": mt5.TRADE_ACTION_SLTP,
                            "symbol": symbol,
                            "position": pos.ticket,
                            "sl": new_sl,
                            "tp": pos.tp,
                        }
                        mt5.order_send(modify_request)
            elif pos.type == mt5.POSITION_TYPE_SELL:
                price = mt5.symbol_info_tick(symbol).ask
                tp_distance = pos.price_open - pos.tp
                trigger_price = pos.price_open - tp_distance * trigger_ratio
                if price <= trigger_price:
                    new_sl = price + trailing_pips * point
                    if pos.sl is None or (pos.price_open - price) / point > trailing_pips and (pos.sl is None or new_sl < pos.sl):
                        modify_request = {
                            "action": mt5.TRADE_ACTION_SLTP,
                            "symbol": symbol,
                            "position": pos.ticket,
                            "sl": new_sl,
                            "tp": pos.tp,
                        }
                        mt5.order_send(modify_request)

# --- ฟังก์ชันจัดการกำไร: ปิดออเดอร์เมื่อมีกำไรดี ---
def manage_profit_positions(symbol):
    """
    ตรวจสอบและปิดออเดอร์ที่มีกำไรเพื่อล็อคกำไรไว้
    """
    if not PROFIT_MANAGEMENT_ENABLED:
        return
        
    positions = mt5.positions_get(symbol=symbol)
    if not positions:
        return
        
    for pos in positions:
        symbol_info = mt5.symbol_info(symbol)
        point = symbol_info.point
        
        # คำนวณกำไรปัจจุบันเป็น pips
        if pos.type == mt5.POSITION_TYPE_BUY:
            current_price = mt5.symbol_info_tick(symbol).bid
            profit_pips = (current_price - pos.price_open) / point
        else:  # SELL
            current_price = mt5.symbol_info_tick(symbol).ask
            profit_pips = (pos.price_open - current_price) / point
        
        # ถ้ากำไรมากกว่าขั้นต่ำที่กำหนด
        if profit_pips >= MIN_PROFIT_PIPS:
            # คำนวณกำไรเป้าหมาย (จาก TP เดิม)
            if pos.type == mt5.POSITION_TYPE_BUY:
                max_profit_pips = (pos.tp - pos.price_open) / point if pos.tp > 0 else tp_pips
            else:
                max_profit_pips = (pos.price_open - pos.tp) / point if pos.tp > 0 else tp_pips
            
            # ถ้ากำไรปัจจุบันถึง % ที่กำหนดของกำไรเป้าหมาย หรือ กำไรมากกว่าเกณฑ์
            profit_ratio = profit_pips / max_profit_pips if max_profit_pips > 0 else 0
            
            should_close = False
            close_reason = ""
            
            # เงื่อนไข 1: กำไรเกินเกณฑ์สูงสุด - ปิดทันที
            if profit_pips >= MAX_PROFIT_THRESHOLD:
                should_close = True
                close_reason = f"max_profit_hit"
            
            # เงื่อนไข 2: กำไรถึงเปอร์เซ็นต์เป้าหมาย
            elif profit_ratio >= TARGET_PROFIT_RATIO:
                should_close = True
                close_reason = f"target_ratio_hit"
            
            # เงื่อนไข 3: กำไรเกิน quick profit threshold และมีแนวโน้มกลับตัว
            elif profit_pips >= QUICK_PROFIT_THRESHOLD:
                # เพิ่มเติม: สามารถเช็คแนวโน้มการกลับตัวได้ที่นี่
                # เช่น เช็ค RSI overbought/oversold, candlestick pattern ฯลฯ
                should_close = True
                close_reason = f"quick_profit_secure"
            
            if should_close:
                print(f"🎯 Closing position {pos.ticket} for {symbol}: {close_reason} (Profit: {profit_pips:.1f} pips)")
                close_position_by_ticket(pos.ticket, symbol, close_reason)

# --- ระบบแก้ไม้ (Hedging System) ---
def check_hedge_opportunity(symbol):
    """
    ตรวจสอบและดำเนินการแก้ไม้เมื่อจำเป็น
    """
    if not HEDGE_ENABLED:
        return
        
    positions = mt5.positions_get(symbol=symbol)
    if not positions:
        return
        
    symbol_info = mt5.symbol_info(symbol)
    point = symbol_info.point
    
    for pos in positions:
        # คำนวณขาดทุนปัจจุบัน
        if pos.type == mt5.POSITION_TYPE_BUY:
            current_price = mt5.symbol_info_tick(symbol).bid
            loss_pips = (pos.price_open - current_price) / point
        else:  # SELL
            current_price = mt5.symbol_info_tick(symbol).ask
            loss_pips = (current_price - pos.price_open) / point
        
        # ถ้าขาดทุนเกินเกณฑ์
        if loss_pips >= HEDGE_LOSS_THRESHOLD:
            # เช็คว่าได้แก้ไม้ไปแล้วกี่เลเวล
            hedge_count = count_hedge_positions(symbol, pos.ticket)
            
            if hedge_count < HEDGE_MAX_LEVELS:
                print(f"🔄 Loss detected: {loss_pips:.1f} pips. Starting hedge level {hedge_count + 1}")
                execute_hedge(symbol, pos)

def count_hedge_positions(symbol, original_ticket):
    """
    นับจำนวนออเดอร์แก้ไม้ที่มีอยู่แล้ว
    """
    positions = mt5.positions_get(symbol=symbol)
    if not positions:
        return 0
        
    hedge_count = 0
    for pos in positions:
        if pos.ticket != original_ticket and "hedge" in pos.comment.lower():
            hedge_count += 1
    
    return hedge_count

def execute_hedge(symbol, original_position):
    """
    ทำการแก้ไม้โดยเปิดออเดอร์ตรงข้าม
    """
    try:
        symbol_info = mt5.symbol_info(symbol)
        point = symbol_info.point
        
        # กำหนดทิศทางตรงข้าม
        if original_position.type == mt5.POSITION_TYPE_BUY:
            hedge_type = mt5.ORDER_TYPE_SELL
            price = mt5.symbol_info_tick(symbol).bid
        else:
            hedge_type = mt5.ORDER_TYPE_BUY
            price = mt5.symbol_info_tick(symbol).ask
        
        # คำนวณล็อตแก้ไม้
        hedge_lot = original_position.volume * HEDGE_LOT_MULTIPLIER
        hedge_lot = min(hedge_lot, MAXIMUM_LOT_VALUE)  # ไม่เกินล็อตสูงสุด
        hedge_lot = max(MINIMUM_LOT_VALUE, hedge_lot)  # ไม่ต่ำกว่าล็อตขั้นต่ำ
        
        # ปรับให้เป็น lot step ที่ถูกต้อง
        lot_step = symbol_info.volume_step
        hedge_lot = round(hedge_lot / lot_step) * lot_step
        
        # กำหนด SL และ TP สำหรับการแก้ไม้
        if hedge_type == mt5.ORDER_TYPE_BUY:
            sl = price - (HEDGE_LOSS_THRESHOLD * point)
            tp = price + (HEDGE_LOSS_THRESHOLD * 0.8 * point)  # TP ใกล้หน่อย
        else:
            sl = price + (HEDGE_LOSS_THRESHOLD * point)
            tp = price - (HEDGE_LOSS_THRESHOLD * 0.8 * point)
        
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": hedge_lot,
            "type": hedge_type,
            "price": price,
            "sl": sl,
            "tp": tp,
            "deviation": 20,
            "magic": 123457,  # Magic number ต่างกันเพื่อแยกออเดอร์แก้ไม้
            "comment": f"hedge_{original_position.ticket}",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        
        result = mt5.order_send(request)
        if result.retcode == mt5.TRADE_RETCODE_DONE:
            hedge_type_str = "BUY" if hedge_type == mt5.ORDER_TYPE_BUY else "SELL"
            print(f"✅ Hedge order opened: {hedge_type_str} {hedge_lot} lots at {price}")
            log_trade(symbol, hedge_type_str.lower(), price, sl, tp, hedge_lot, result.order, 'hedge_opened')
        else:
            print(f"❌ Failed to open hedge order: {result.comment}")
            
    except Exception as e:
        print(f"❌ Error executing hedge: {e}")

def check_break_even_close(symbol):
    """
    ตรวจสอบและปิดออเดอร์ทั้งหมดเมื่อรวมกันแล้ว break even หรือมีกำไร
    """
    if not HEDGE_BREAK_EVEN_ENABLED:
        return
        
    positions = mt5.positions_get(symbol=symbol)
    if not positions or len(positions) < 2:  # ต้องมีอย่างน้อย 2 ออเดอร์
        return
        
    symbol_info = mt5.symbol_info(symbol)
    point = symbol_info.point
    total_profit_pips = 0
    
    # คำนวณกำไรรวมทั้งหมด
    for pos in positions:
        if pos.type == mt5.POSITION_TYPE_BUY:
            current_price = mt5.symbol_info_tick(symbol).bid
            profit_pips = (current_price - pos.price_open) / point * pos.volume
        else:
            current_price = mt5.symbol_info_tick(symbol).ask
            profit_pips = (pos.price_open - current_price) / point * pos.volume
        
        total_profit_pips += profit_pips
    
    # ถ้ารวมกันแล้วเป็น break even หรือมีกำไร
    if total_profit_pips >= -2:  # อนุญาตให้ขาดทุนเล็กน้อย 2 pips
        print(f"🎯 Break even detected! Total P&L: {total_profit_pips:.1f} pips. Closing all positions.")
        close_all_symbol_positions(symbol, "break_even")

def close_all_symbol_positions(symbol, reason="manual"):
    """
    ปิดออเดอร์ทั้งหมดของ symbol เฉพาะ
    """
    positions = mt5.positions_get(symbol=symbol)
    if not positions:
        return
        
    closed_count = 0
    for pos in positions:
        if close_position_by_ticket(pos.ticket, symbol, reason):
            closed_count += 1
    
    print(f"✅ Closed {closed_count} positions for {symbol}. Reason: {reason}")

def show_hedge_status(symbol):
    """
    แสดงสถานะการแก้ไม้
    """
    positions = mt5.positions_get(symbol=symbol)
    if not positions:
        return
        
    original_positions = []
    hedge_positions = []
    
    for pos in positions:
        if "hedge" in pos.comment.lower():
            hedge_positions.append(pos)
        else:
            original_positions.append(pos)
    
    if hedge_positions:
        print(f"\n🔄 HEDGE STATUS for {symbol}:")
        print(f"   Original positions: {len(original_positions)}")
        print(f"   Hedge positions: {len(hedge_positions)}")
        
        # คำนวณ P&L รวม
        symbol_info = mt5.symbol_info(symbol)
        point = symbol_info.point
        total_profit = 0
        
        for pos in positions:
            if pos.type == mt5.POSITION_TYPE_BUY:
                current_price = mt5.symbol_info_tick(symbol).bid
                profit_pips = (current_price - pos.price_open) / point * pos.volume
            else:
                current_price = mt5.symbol_info_tick(symbol).ask
                profit_pips = (pos.price_open - current_price) / point * pos.volume
            total_profit += profit_pips
        
        status_icon = "🟢" if total_profit > 0 else "🔴" if total_profit < -5 else "⚪"
        print(f"   {status_icon} Combined P&L: {total_profit:.1f} pips")

def set_minimum_lot_mode(enabled=True):
    """
    เปิด/ปิดโหมดใช้ล็อตขั้นต่ำเสมอ
    """
    global USE_MINIMUM_LOT
    USE_MINIMUM_LOT = enabled
    status = "เปิดใช้งาน" if enabled else "ปิดใช้งาน"
    print(f"⚙️ โหมดล็อตขั้นต่ำ: {status}")
    return enabled

def set_lot_range(min_lot=None, max_lot=None):
    """
    กำหนดช่วงล็อตขั้นต่ำและสูงสุด
    """
    global MINIMUM_LOT_VALUE, MAXIMUM_LOT_VALUE
    
    if min_lot is not None:
        MINIMUM_LOT_VALUE = max(0.01, min_lot)  # ไม่ให้ต่ำกว่า 0.01
        print(f"⚙️ กำหนดล็อตขั้นต่ำ: {MINIMUM_LOT_VALUE}")
    
    if max_lot is not None:
        MAXIMUM_LOT_VALUE = max(MINIMUM_LOT_VALUE, max_lot)  # ไม่ให้ต่ำกว่าขั้นต่ำ
        print(f"⚙️ กำหนดล็อตสูงสุด: {MAXIMUM_LOT_VALUE}")
    
    return MINIMUM_LOT_VALUE, MAXIMUM_LOT_VALUE

def set_symbol_lot(symbol, lot_size):
    """
    กำหนดล็อตสำหรับ symbol เฉพาะ
    """
    global SYMBOL_SPECIFIC_LOTS
    SYMBOL_SPECIFIC_LOTS[symbol] = lot_size
    print(f"⚙️ กำหนดล็อตสำหรับ {symbol}: {lot_size}")
    return lot_size

# ฟังก์ชันสำหรับใช้ในขณะที่บอทกำลังทำงาน
def update_lot_settings():
    """
    อัปเดตการตั้งค่าจาก config.json ใหม่
    """
    global config, USE_MINIMUM_LOT, MINIMUM_LOT_VALUE, MAXIMUM_LOT_VALUE, FORCE_CRYPTO_MIN_LOT, SYMBOL_SPECIFIC_LOTS
    
    try:
        with open('config.json', 'r') as f:
            config = json.load(f)
        
        lot_config = config.get('lot_management', {})
        USE_MINIMUM_LOT = lot_config.get('use_minimum_lot', False)
        MINIMUM_LOT_VALUE = lot_config.get('minimum_lot_value', 0.01)
        MAXIMUM_LOT_VALUE = lot_config.get('maximum_lot_value', 1.0)
        FORCE_CRYPTO_MIN_LOT = lot_config.get('force_crypto_min_lot', True)
        SYMBOL_SPECIFIC_LOTS = lot_config.get('symbol_specific_lots', {})
        
        print("✅ อัปเดตการตั้งค่าล็อตเรียบร้อย")
        show_lot_settings()
        
    except Exception as e:
        print(f"❌ ไม่สามารถอัปเดตการตั้งค่าได้: {e}")

# --- ฟังก์ชันควบคุมระบบแก้ไม้ ---
def enable_hedge_system(enabled=True):
    """
    เปิด/ปิดระบบแก้ไม้
    """
    global HEDGE_ENABLED
    HEDGE_ENABLED = enabled
    status = "เปิดใช้งาน" if enabled else "ปิดใช้งาน"
    print(f"🔄 ระบบแก้ไม้: {status}")
    return enabled

def set_hedge_parameters(loss_threshold=None, multiplier=None, max_levels=None):
    """
    ตั้งค่าพารามิเตอร์การแก้ไม้
    """
    global HEDGE_LOSS_THRESHOLD, HEDGE_MULTIPLIER, HEDGE_MAX_LEVELS
    
    if loss_threshold is not None:
        HEDGE_LOSS_THRESHOLD = max(5, loss_threshold)  # อย่างน้อย 5 pips
        print(f"🔄 เกณฑ์ขาดทุนสำหรับแก้ไม้: {HEDGE_LOSS_THRESHOLD} pips")
    
    if multiplier is not None:
        HEDGE_MULTIPLIER = max(1.0, multiplier)  # อย่างน้อย 1 เท่า
        print(f"🔄 ตัวคูณล็อตแก้ไม้: {HEDGE_MULTIPLIER}x")
    
    if max_levels is not None:
        HEDGE_MAX_LEVELS = max(1, max_levels)  # อย่างน้อย 1 เลเวล
        print(f"🔄 จำนวนเลเวลแก้ไม้สูงสุด: {HEDGE_MAX_LEVELS}")
    
    return HEDGE_LOSS_THRESHOLD, HEDGE_MULTIPLIER, HEDGE_MAX_LEVELS

def close_all_hedge_positions():
    """
    ปิดออเดอร์แก้ไม้ทั้งหมด (เก็บออเดอร์หลักไว้)
    """
    closed_count = 0
    for symbol in symbols:
        positions = mt5.positions_get(symbol=symbol)
        if positions:
            for pos in positions:
                if "hedge" in pos.comment.lower():
                    if close_position_by_ticket(pos.ticket, symbol, "manual_hedge_close"):
                        closed_count += 1
    
    print(f"✅ ปิดออเดอร์แก้ไม้ทั้งหมด: {closed_count} ออเดอร์")
    return closed_count

def show_hedge_settings():
    """
    แสดงการตั้งค่าระบบแก้ไม้
    """
    print("\n" + "="*50)
    print("🔄 HEDGE MANAGEMENT SETTINGS")
    print("="*50)
    print(f"🔹 Hedge enabled: {HEDGE_ENABLED}")
    print(f"🔹 Loss threshold: {HEDGE_LOSS_THRESHOLD} pips")
    print(f"🔹 Lot multiplier: {HEDGE_LOT_MULTIPLIER}x")
    print(f"🔹 Max levels: {HEDGE_MAX_LEVELS}")
    print(f"🔹 Break even close: {HEDGE_BREAK_EVEN_ENABLED}")
    print("="*50 + "\n")

def update_hedge_settings():
    """
    อัปเดตการตั้งค่าระบบแก้ไม้จาก config.json
    """
    global config, HEDGE_ENABLED, HEDGE_LOSS_THRESHOLD, HEDGE_MULTIPLIER, HEDGE_MAX_LEVELS, HEDGE_BREAK_EVEN_ENABLED
    
    try:
        with open('config.json', 'r') as f:
            config = json.load(f)
        
        hedge_config = config.get('hedge_management', {})
        HEDGE_ENABLED = hedge_config.get('enabled', True)
        HEDGE_LOSS_THRESHOLD = hedge_config.get('loss_threshold_pips', 30)
        HEDGE_MULTIPLIER = hedge_config.get('lot_multiplier', 1.0)
        HEDGE_MAX_LEVELS = hedge_config.get('max_levels', 5)
        HEDGE_BREAK_EVEN_ENABLED = hedge_config.get('break_even_enabled', False)
        
        print("✅ อัปเดตการตั้งค่าระบบแก้ไม้เรียบร้อย")
        show_hedge_settings()
        
    except Exception as e:
        print(f"❌ ไม่สามารถอัปเดตการตั้งค่าระบบแก้ไม้ได้: {e}")

def show_lot_settings():
    """
    แสดงการตั้งค่าล็อตปัจจุบัน
    """
    print("\n" + "="*50)
    print("⚙️  LOT MANAGEMENT SETTINGS")
    print("="*50)
    print(f"🔹 Use minimum lot always: {USE_MINIMUM_LOT}")
    print(f"🔹 Minimum lot value: {MINIMUM_LOT_VALUE}")
    print(f"🔹 Maximum lot value: {MAXIMUM_LOT_VALUE}")
    print(f"🔹 Force crypto min lot: {FORCE_CRYPTO_MIN_LOT}")
    print(f"🔹 Risk percent: {risk_percent}%")
    
    if SYMBOL_SPECIFIC_LOTS:
        print(f"🔹 Symbol specific lots:")
        for symbol, lot in SYMBOL_SPECIFIC_LOTS.items():
            print(f"   {symbol}: {lot}")
    
    print("\n📊 Current symbol lot info:")
    for symbol in symbols:
        symbol_info = mt5.symbol_info(symbol)
        if symbol_info:
            calculated_lot = calc_lot(sl_pips, symbol)
            print(f"🔸 {symbol}:")
            print(f"   Broker min lot: {symbol_info.volume_min}")
            print(f"   Broker max lot: {symbol_info.volume_max}")
            print(f"   Lot step: {symbol_info.volume_step}")
            print(f"   Calculated lot (SL {sl_pips} pips): {calculated_lot}")
        else:
            print(f"❌ {symbol}: Cannot get symbol info")
    
    print("="*50 + "\n")

def show_current_positions():
    """
    แสดงสถานะออเดอร์ปัจจุบันและกำไร/ขาดทุน
    """
    print("\n" + "="*60)
    print("📊 CURRENT POSITIONS STATUS")
    print("="*60)
    
    total_profit_pips = 0
    total_positions = 0
    
    for symbol in symbols:
        positions = mt5.positions_get(symbol=symbol)
        if positions:
            print(f"\n🔹 {symbol}:")
            symbol_info = mt5.symbol_info(symbol)
            point = symbol_info.point
            
            for pos in positions:
                total_positions += 1
                
                # คำนวณกำไรปัจจุบัน
                if pos.type == mt5.POSITION_TYPE_BUY:
                    current_price = mt5.symbol_info_tick(symbol).bid
                    profit_pips = (current_price - pos.price_open) / point
                    type_str = "BUY"
                else:
                    current_price = mt5.symbol_info_tick(symbol).ask
                    profit_pips = (pos.price_open - current_price) / point
                    type_str = "SELL"
                
                total_profit_pips += profit_pips
                
                # แสดงสถานะ
                profit_status = "🟢" if profit_pips > 0 else "🔴" if profit_pips < 0 else "⚪"
                print(f"  {profit_status} Ticket: {pos.ticket} | {type_str} | Volume: {pos.volume}")
                print(f"    Entry: {pos.price_open:.5f} | Current: {current_price:.5f}")
                print(f"    Profit: {profit_pips:+.1f} pips | SL: {pos.sl:.5f} | TP: {pos.tp:.5f}")
    
    if total_positions == 0:
        print("  📭 No open positions")
    else:
        print(f"\n💰 TOTAL: {total_positions} positions, {total_profit_pips:+.1f} pips")
    
    print("="*60 + "\n")

def close_position_by_ticket(ticket, reason="profit taking"):
    """
    ปิดออเดอร์ตาม ticket number - แก้ไขแล้ว
    """
    pos = mt5.positions_get(ticket=ticket)
    if not pos:
        return False
    
    pos = pos[0]  # เพราะ positions_get คืนค่าเป็น tuple
    symbol = pos.symbol  # ดึง symbol จากออเดอร์
    
    # คำนวณกำไรก่อนปิด
    symbol_info = mt5.symbol_info(symbol)
    point = symbol_info.point
    
    if pos.type == mt5.POSITION_TYPE_BUY:
        current_price = mt5.symbol_info_tick(symbol).bid
        profit_pips = (current_price - pos.price_open) / point
        order_type = mt5.ORDER_TYPE_SELL
        price = current_price
    else:
        current_price = mt5.symbol_info_tick(symbol).ask
        profit_pips = (pos.price_open - current_price) / point
        order_type = mt5.ORDER_TYPE_BUY
        price = current_price
    
    close_request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": pos.volume,
        "type": order_type,
        "position": ticket,
        "price": price,
        "deviation": 20,
        "magic": pos.magic,  # ใช้ magic เดิมของออเดอร์
        "comment": f"close: {reason}",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }
    
    result = mt5.order_send(close_request)
    if result.retcode == mt5.TRADE_RETCODE_DONE:
        print(f"✅ Position {ticket} closed successfully. Profit: {profit_pips:.1f} pips. Reason: {reason}")
        # Log การปิดออเดอร์
        order_type_str = "buy" if pos.type == mt5.POSITION_TYPE_BUY else "sell"
        log_trade(symbol, order_type_str, pos.price_open, pos.sl, pos.tp, pos.volume, ticket, f"closed_{reason}", profit_pips)
        return True
    else:
        print(f"❌ Failed to close position {ticket}. Error: {result.comment}")
        return False

def log_trade(symbol, order_type, price, sl, tp, volume, ticket, result, profit=None):
    log_file = 'trade_log.csv'
    file_exists = os.path.isfile(log_file)
    with open(log_file, 'a', newline='', encoding='utf-8') as csvfile:
        writer = csv.writer(csvfile)
        if not file_exists:
            writer.writerow(['datetime', 'symbol', 'type', 'price', 'sl', 'tp', 'volume', 'ticket', 'result', 'profit'])
        writer.writerow([
            datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            symbol,
            order_type,
            price,
            sl,
            tp,
            volume,
            ticket,
            result,
            profit if profit is not None else ''
        ])

# ตั้งค่า MT5
mt5.initialize()

def open_order(order_type, symbol):
    if order_type == "buy":
        mt5_order_type = mt5.ORDER_TYPE_BUY
        if already_has_order("sell", symbol):
            print(f"Cannot open BUY for {symbol} because SELL is already open.")
            return
    elif order_type == "sell":
        mt5_order_type = mt5.ORDER_TYPE_SELL
        if already_has_order("buy", symbol):
            print(f"Cannot open SELL for {symbol} because BUY is already open.")
            return
    else:
        return

    if already_has_order(order_type, symbol):
        print(f"Already has an order of type {order_type} for {symbol}. Skipping.")
        return

    symbol_info = mt5.symbol_info(symbol)
    point = symbol_info.point
    # ใช้ trade_stops_level แทน stop_level และ fallback เป็น 0 ถ้าไม่มี
    stop_level = getattr(symbol_info, 'trade_stops_level', 0)
    if stop_level is None:
        stop_level = 0
    stop_level = stop_level * point
    volume = calc_lot(sl_pips, symbol)
    deviation = 20
    price = mt5.symbol_info_tick(symbol).ask if mt5_order_type == mt5.ORDER_TYPE_BUY else mt5.symbol_info_tick(symbol).bid

    rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 20)
    df = pd.DataFrame(rates)
    lookback = 10
    rr_ratio = 1.3  # ปรับ RR ให้ใกล้ขึ้น
    if mt5_order_type == mt5.ORDER_TYPE_BUY:
        swing_low = find_swing_low(df, lookback)
        sl = swing_low - 5 * point  # SL กว้างขึ้น
        tp = price + rr_ratio * (price - sl)
        # --- ตรวจสอบ stop level ---
        if price - sl < stop_level:
            sl = price - stop_level
        if tp - price < stop_level:
            tp = price + stop_level
    else:
        swing_high = find_swing_high(df, lookback)
        sl = swing_high + 5 * point
        tp = price - rr_ratio * (sl - price)
        # --- ตรวจสอบ stop level ---
        if sl - price < stop_level:
            sl = price + stop_level
        if price - tp < stop_level:
            tp = price - stop_level

    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": volume,
        "type": mt5_order_type,
        "price": price,
        "sl": sl,
        "tp": tp,
        "deviation": deviation,
        "magic": MAGIC_NUMBER,
        "comment": "Python script",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_FOK,
    }

    result = mt5.order_send(request)
    if result.retcode == mt5.TRADE_RETCODE_DONE:
        print(f"Order {order_type} {symbol} opened successfully. Ticket: {result.order}")
        log_trade(symbol, order_type, price, sl, tp, volume, result.order, 'opened')
    else:
        print(f"Failed to open order {order_type} {symbol}. Error: {result.comment}")
        log_trade(symbol, order_type, price, sl, tp, volume, '-', f'fail:{result.comment}')

def already_has_order(order_type, symbol):
    positions = mt5.positions_get(symbol=symbol)
    if positions is None:
        return False
    for pos in positions:
        if (order_type == "buy" and pos.type == mt5.POSITION_TYPE_BUY) or \
           (order_type == "sell" and pos.type == mt5.POSITION_TYPE_SELL):
            return True
    return False

def analyze_trades(deep=False):
    import pandas as pd
    import matplotlib.pyplot as plt
    log_file = 'trade_log.csv'
    if not os.path.isfile(log_file):
        print('No trade log found.')
        return
    df = pd.read_csv(log_file)
    print('--- Trade Log Summary ---')
    print(f"Total trades: {len(df)}")
    print(df['type'].value_counts())
    print('--- SL/TP Stats (entry vs sl/tp) ---')
    if 'result' in df.columns:
        print(df['result'].value_counts())
    print('--- SL/TP Distance (mean) ---')
    print('Mean SL distance:', (abs(df['price'] - df['sl'])).mean())
    print('Mean TP distance:', (abs(df['tp'] - df['price'])).mean())
    print('--------------------------')
    if not deep:
        return
    # --- เชิงลึก ---
    # 1. อัตราชน SL/TP (ต้องมีคอลัมน์ result ที่บันทึกว่า sl/tp/hit/closed)
    if 'result' in df.columns:
        print('--- Win/Loss Rate ---')
        print(df['result'].value_counts(normalize=True))
    # 2. กำไร/ขาดทุนรวม (ต้องมีคอลัมน์ profit ถ้ามี)
    if 'profit' in df.columns:
        print('Total profit:', df['profit'].sum())
        print('Mean profit per trade:', df['profit'].mean())
    # 3. กราฟ equity curve (ถ้ามี profit)
    if 'profit' in df.columns:
        df['equity'] = df['profit'].cumsum()
        plt.figure(figsize=(10,4))
        plt.plot(df['equity'])
        plt.title('Equity Curve')
        plt.xlabel('Trade #')
        plt.ylabel('Equity')
        plt.show()
    # 4. กราฟ histogram ของ SL/TP distance
    plt.figure(figsize=(8,3))
    plt.hist(abs(df['price'] - df['sl']), bins=30, alpha=0.7, label='SL distance')
    plt.hist(abs(df['tp'] - df['price']), bins=30, alpha=0.7, label='TP distance')
    plt.legend()
    plt.title('Histogram of SL/TP Distance')
    plt.show()
    # 5. Pie chart win/loss
    if 'result' in df.columns:
        plt.figure(figsize=(4,4))
        df['result'].value_counts().plot.pie(autopct='%1.1f%%')
        plt.title('Win/Loss Ratio')
        plt.ylabel('')
        plt.show()
    # 6. จำนวนไม้แต่ละ symbol
    plt.figure(figsize=(8,3))
    df['symbol'].value_counts().plot.bar()
    plt.title('Trades per Symbol')
    plt.show()
    # 7. จำนวนไม้แต่ละช่วงเวลา (hour of day)
    if 'datetime' in df.columns:
        df['hour'] = pd.to_datetime(df['datetime']).dt.hour
        plt.figure(figsize=(8,3))
        df['hour'].value_counts().sort_index().plot.bar()
        plt.title('Trades per Hour')
        plt.xlabel('Hour of Day')
        plt.show()
# เรียกใช้ analyze_trades(deep=True) เพื่อดูเชิงลึก

# === ฟังก์ชันตัวอย่างการใช้งานระบบแก้ไม้ ===
"""
ตัวอย่างการใช้งานระบบแก้ไม้:

1. เปิด/ปิดระบบแก้ไม้:
   enable_hedge_system(True)  # เปิดใช้งาน
   enable_hedge_system(False) # ปิดใช้งาน

2. ตั้งค่าพารามิเตอร์:
   set_hedge_parameters(
       loss_threshold=25,    # แก้ไม้เมื่อขาดทุน 25 pips
       multiplier=2.0,       # ล็อตแก้ไม้เป็น 2 เท่า
       max_levels=2          # แก้ไม้ได้สูงสุด 2 เลเวล
   )

3. ปิดออเดอร์แก้ไม้ทั้งหมด:
   close_all_hedge_positions()

4. ปิดออเดอร์ทั้งหมดของ symbol:
   close_all_symbol_positions("BTCUSDm", "manual")

5. แสดงการตั้งค่า:
   show_hedge_settings()

6. อัปเดตการตั้งค่าจาก config.json:
   update_hedge_settings()
"""

# เพิ่มฟังก์ชันแก้ไม้ที่ปรับปรุงแล้ว

def improved_hedge_system(symbol):
    """
    ระบบแก้ไม้ที่ปรับปรุงแล้ว - ตรวจสอบและเปิดออเดอร์แก้ไม้อย่างละเอียด
    """
    if not HEDGE_ENABLED:
        return

    # ดึงออเดอร์ทั้งหมดของ symbol
    all_positions = mt5.positions_get(symbol=symbol)
    if not all_positions:
        return

    # Filter ออเดอร์หลักและออเดอร์แก้ไม้ด้วย magic number
    main_positions = [pos for pos in all_positions if getattr(pos, 'magic', None) == MAGIC_NUMBER]
    hedge_positions = [pos for pos in all_positions if getattr(pos, 'magic', None) == HEDGE_MAGIC_NUMBER]

    symbol_info = mt5.symbol_info(symbol)
    point = symbol_info.point

    print(f"\n🔄 ตรวจสอบระบบแก้ไม้สำหรับ {symbol}:")
    print(f"📊 ออเดอร์หลัก: {len(main_positions)} ออเดอร์")
    print(f"📊 ออเดอร์แก้ไม้: {len(hedge_positions)} ออเดอร์")

    for main_pos in main_positions:
        # คำนวณขาดทุนปัจจุบัน
        if main_pos.type == mt5.POSITION_TYPE_BUY:
            current_price = mt5.symbol_info_tick(symbol).bid
            loss_pips = (main_pos.price_open - current_price) / point
        else:
            current_price = mt5.symbol_info_tick(symbol).ask
            loss_pips = (current_price - main_pos.price_open) / point

        print(f"🔹 ออเดอร์ {main_pos.ticket}: {loss_pips:.1f} pips")

        # ถ้าขาดทุนเกินเกณฑ์
        if loss_pips >= HEDGE_LOSS_THRESHOLD:
            # นับจำนวนออเดอร์แก้ไม้ที่เกี่ยวข้องกับออเดอร์หลักนี้
            related_hedges = 0
            for hedge_pos in hedge_positions:
                if ((main_pos.type == mt5.POSITION_TYPE_BUY and hedge_pos.type == mt5.POSITION_TYPE_SELL) or
                    (main_pos.type == mt5.POSITION_TYPE_SELL and hedge_pos.type == mt5.POSITION_TYPE_BUY)):
                    related_hedges += 1

            expected_hedges = min(int(loss_pips / HEDGE_LOSS_THRESHOLD), HEDGE_MAX_LEVELS)

            print(f"⚡ ขาดทุน {loss_pips:.1f} pips - ควรมีแก้ไม้ {expected_hedges} ตัว, มีอยู่ {related_hedges} ตัว")

            if related_hedges < expected_hedges and related_hedges < HEDGE_MAX_LEVELS:
                hedge_type = mt5.POSITION_TYPE_SELL if main_pos.type == mt5.POSITION_TYPE_BUY else mt5.POSITION_TYPE_BUY
                hedge_lot = main_pos.volume * HEDGE_LOT_MULTIPLIER
                hedge_lot = max(symbol_info.volume_min, hedge_lot)
                hedge_lot = min(MAXIMUM_LOT_VALUE, hedge_lot)
                hedge_lot = round(hedge_lot / symbol_info.volume_step) * symbol_info.volume_step

                print(f"🚀 เปิดออเดอร์แก้ไม้เพิ่ม: {'SELL' if hedge_type == mt5.POSITION_TYPE_SELL else 'BUY'} {hedge_lot} lots")
                result = open_hedge_position(symbol, hedge_type, hedge_lot, f"Hedge Level {related_hedges + 1}")

                if result:
                    print(f"✅ เปิดออเดอร์แก้ไม้สำเร็จ: Ticket {result}")
                else:
                    print(f"❌ เปิดออเดอร์แก้ไม้ไม่สำเร็จ")

def open_hedge_position(symbol, order_type, lot, comment):
    """
    เปิดออเดอร์แก้ไม้ - แก้ไขแล้ว
    """
    try:
        tick = mt5.symbol_info_tick(symbol)
        if not tick:
            return False
            
        if order_type == mt5.POSITION_TYPE_BUY:
            price = tick.ask
            tp = price + (tp_pips * mt5.symbol_info(symbol).point)
            sl = price - (sl_pips * mt5.symbol_info(symbol).point)
        else:
            price = tick.bid
            tp = price - (tp_pips * mt5.symbol_info(symbol).point)
            sl = price + (sl_pips * mt5.symbol_info(symbol).point)
        
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": lot,
            "type": mt5.ORDER_TYPE_BUY if order_type == mt5.POSITION_TYPE_BUY else mt5.ORDER_TYPE_SELL,
            "price": price,
            "tp": tp,
            "sl": sl,
            "magic": HEDGE_MAGIC_NUMBER,  # ใช้ Magic Number แยก
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        
        result = mt5.order_send(request)
        
        if result.retcode == mt5.TRADE_RETCODE_DONE:
            order_type_str = "BUY" if order_type == mt5.POSITION_TYPE_BUY else "SELL"
            print(f"✅ Hedge order opened: {order_type_str} {lot} lots at {price}")
            log_trade(symbol, order_type_str.lower(), price, sl, tp, lot, result.order, comment)
            return result.order
        else:
            print(f"❌ Error opening hedge: {result.retcode}")
            return False
            
    except Exception as e:
        print(f"❌ Exception in open_hedge_position: {e}")
        return False

def check_hedge_break_even(symbol):
    """
    ตรวจสอบและปิดออเดอร์เมื่อรวมกันแล้ว break even
    """
    if not HEDGE_BREAK_EVEN_ENABLED:
        return
        
    main_positions = mt5.positions_get(symbol=symbol, magic=MAGIC_NUMBER)
    hedge_positions = mt5.positions_get(symbol=symbol, magic=HEDGE_MAGIC_NUMBER)
    
    if not main_positions or not hedge_positions:
        return
        
    total_profit = 0
    total_positions = []
    
    # รวมกำไร/ขาดทุนจากออเดอร์หลัก
    if main_positions:
        for pos in main_positions:
            total_profit += pos.profit
            total_positions.append(pos)
    
    # รวมกำไร/ขาดทุนจากออเดอร์แก้ไม้
    if hedge_positions:
        for pos in hedge_positions:
            total_profit += pos.profit
            total_positions.append(pos)
    
    print(f"💰 P&L รวมทั้งหมด: ${total_profit:.2f}")
    
    # ถ้ารวมกันแล้วเกือบ break even หรือได้กำไรเล็กน้อย
    if total_profit >= -2.0:  # ขาดทุนไม่เกิน $2 หรือได้กำไร
        print(f"🎯 ถึงจุด Break Even! กำลังปิดออเดอร์ทั้งหมด...")
        
        for pos in total_positions:
            close_result = close_position_by_ticket(pos.ticket, "Break Even Auto Close")
            if close_result:
                print(f"✅ ปิดออเดอร์ {pos.ticket} สำเร็จ")
            else:
                print(f"❌ ปิดออเดอร์ {pos.ticket} ไม่สำเร็จ")

# เพิ่มในลูปหลัก
def main_loop():
    """ลูปหลักที่ปรับปรุงแล้ว"""
    cycle = 0
    
    while True:
        try:
            cycle += 1
            print(f"\n{'='*60}")
            print(f"🔄 CYCLE {cycle} - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            print(f"{'='*60}")
            
            # ตรวจสอบการเชื่อมต่อ
            if not mt5.terminal_info().connected:
                print("❌ การเชื่อมต่อขาดหาย กำลังเชื่อมต่อใหม่...")
                if not initialize_mt5():
                    time.sleep(30)
                    continue
            
            # ตรวจสอบ drawdown
            if check_drawdown():
                print("⛔ เกิน Max Drawdown - หยุดเทรด")
                time.sleep(60)
                continue
            
            for symbol in symbols:
                # แสดงสถานะปัจจุบัน
                if cycle % 10 == 0:
                    show_current_positions()
                
                # ระบบจัดการกำไร
                manage_profit_positions(symbol)
                
                # ระบบแก้ไม้ที่ปรับปรุงแล้ว
                improved_hedge_system(symbol)
                
                # ตรวจสอบ break even
                check_hedge_break_even(symbol)
                
                # เทรดปกติ (ถ้ายังไม่เกิน max trades)
                current_positions = mt5.positions_get(symbol=symbol, magic=MAGIC_NUMBER)
                if not current_positions or len(current_positions) < max_open_trades:
                    # เรียกฟังก์ชันเทรดปกติของคุณที่นี่
                    pass
            
            # พักระหว่างรอบ
            time.sleep(10)  # ลดเวลาพักเพื่อตรวจสอบบ่อยขึ้น
            
        except Exception as e:
            print(f"❌ Error in main loop: {e}")
            time.sleep(30)

try:
    loop_count = 0
    while True:
        loop_count += 1
        check_drawdown()
        
        # แสดงสถานะทุก 10 รอบ (ประมาณ 50 นาที ถ้าหน่วงครั้งละ 5 นาที)
        if loop_count % 10 == 1:
            show_current_positions()
            # แสดงสถานะการแก้ไม้
            for symbol in symbols:
                show_hedge_status(symbol)
            
        # แสดงการตั้งค่าล็อตครั้งแรกและทุก 20 รอบ
        if loop_count == 1 or loop_count % 20 == 1:
            show_lot_settings()
            show_hedge_settings()
        
        for symbol in symbols:
            # --- จัดการกำไรก่อน (ปิดออเดอร์ที่มีกำไรดี) ---
            manage_profit_positions(symbol)
            
            # --- ระบบแก้ไม้ที่ปรับปรุงแล้ว (เพิ่มบรรทัดนี้) ---
            improved_hedge_system(symbol)
            
            # --- ตรวจสอบ break even (เพิ่มบรรทัดนี้) ---
            check_hedge_break_even(symbol)
            
            # --- Trailing stop ---
            trailing_stop(symbol)
            
            rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 200)
            df = pd.DataFrame(rates)
            df['time'] = pd.to_datetime(df['time'], unit='s')
            df.set_index('time', inplace=True)
            df['close'] = df['close'].astype(float)

            df['ema5'] = EMA(df['close'], 5)
            df['ema20'] = EMA(df['close'], 20)
            df['rsi'] = RSI(df['close'])
            df['bb_upper'], df['bb_lower'] = BollingerBands(df['close'])
            df['macd'], df['macd_signal'] = MACD(df['close'])
            df['atr'] = ATR(df)

            # --- ดึงข้อมูล timeframe ใหญ่ (M15) ---
            rates_m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 50)
            df_m15 = pd.DataFrame(rates_m15)
            df_m15['ema5'] = EMA(df_m15['close'], 5)
            df_m15['ema20'] = EMA(df_m15['close'], 20)

            signals = []
            if df['ema5'].iloc[-2] < df['ema20'].iloc[-2] and df['ema5'].iloc[-1] > df['ema20'].iloc[-1]:
                signals.append('buy_ma')
            if df['ema5'].iloc[-2] > df['ema20'].iloc[-2] and df['ema5'].iloc[-1] < df['ema20'].iloc[-1]:
                signals.append('sell_ma')
            if df['rsi'].iloc[-1] < 30:
                signals.append('buy_rsi')
            if df['rsi'].iloc[-1] > 70:
                signals.append('sell_rsi')
            if df['close'].iloc[-1] < df['bb_lower'].iloc[-1]:
                signals.append('buy_bb')
            if df['close'].iloc[-1] > df['bb_upper'].iloc[-1]:
                signals.append('sell_bb')
            if df['macd'].iloc[-2] < df['macd_signal'].iloc[-2] and df['macd'].iloc[-1] > df['macd_signal'].iloc[-1]:
                signals.append('buy_macd')
            if df['macd'].iloc[-2] > df['macd_signal'].iloc[-2] and df['macd'].iloc[-1] < df['macd_signal'].iloc[-1]:
                signals.append('sell_macd')
            if is_pinbar(df['open'].iloc[-1], df['high'].iloc[-1], df['low'].iloc[-1], df['close'].iloc[-1]):
                if df['close'].iloc[-1] > df['open'].iloc[-1]:
                    signals.append('buy_pinbar')
                else:
                    signals.append('sell_pinbar')
            # Engulfing pattern
            if df['close'].iloc[-2] < df['open'].iloc[-2] and df['close'].iloc[-1] > df['open'].iloc[-1] and df['close'].iloc[-1] > df['open'].iloc[-2] and df['open'].iloc[-1] < df['close'].iloc[-2]:
                signals.append('buy_engulf')
            if df['close'].iloc[-2] > df['open'].iloc[-2] and df['close'].iloc[-1] < df['open'].iloc[-1] and df['close'].iloc[-1] < df['open'].iloc[-2] and df['open'].iloc[-1] > df['close'].iloc[-2]:
                signals.append('sell_engulf')

            trend = detect_trend(df, lookback=3)
            buy_signals = [s for s in signals if s.startswith('buy')]
            sell_signals = [s for s in signals if s.startswith('sell')]
            print(f"Trend: {trend}, Buy signals: {buy_signals}, Sell signals: {sell_signals}, Orders: buy={already_has_order('buy', symbol)}, sell={already_has_order('sell', symbol)}")
            if trend == 'sideway':
                print("Sideway, skip trade.")
                continue
            # BUY: ต้องมีสัญญาณ >= 1
            if (
                trend == 'up'
                and len(buy_signals) >= 1
                and not already_has_order("buy", symbol)
            ):
                print("Open BUY!")
                open_order("buy", symbol)
            # SELL: ต้องมีสัญญาณ >= 1
            elif (
                trend == 'down'
                and len(sell_signals) >= 1
                and not already_has_order("sell", symbol)
            ):
                print("Open SELL!")
                open_order("sell", symbol)
            else:
                print("No trade condition met.")
        time.sleep(60)  # ลดเหลือ 1 นาที เพื่อเช็คกำไรบ่อยขึ้น
except KeyboardInterrupt:
    print("\nBot stopped by user.")
    mt5.shutdown()