from futu import *
import time

print("开始尝试连接 OpenD...")
start_time = time.time()

try:
    # 测试基础连接
    quote_ctx = OpenQuoteContext(host='127.0.0.1', port=11111)
    print(f"✅ 连接成功！耗时: {time.time() - start_time:.2f} 秒")

    # 测试行情快照
    print("开始拉取恒指快照...")
    ret, data = quote_ctx.get_market_snapshot(['HK.800000'])
    if ret == RET_OK:
        print("✅ 快照拉取成功！现价:", data.iloc[0]['last_price'])
    else:
        print("❌ 快照拉取失败:", data)

    # 测试期权链（这里故意只拉取一个很小的时间窗口测试）
    print("开始拉取期权链测试...")
    # 假设拉取 2026年12月 的期权链（请确保富途 API 是这么传参的）
    ret, option_data = quote_ctx.get_option_chain(code='HK.800000', start='2026-12-01', end='2026-12-31')
    if ret == RET_OK:
        print("✅ 期权链拉取成功！")
    else:
        print("❌ 期权链拉取失败，错误信息:", option_data)

    quote_ctx.close()

except Exception as e:
    print("❌ 发生致命错误:", e)
