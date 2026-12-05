from futu import *

# 注意：这里换回本地的 127.0.0.1
quote_ctx = OpenQuoteContext(host='127.0.0.1', port=11111)

ret, data = quote_ctx.get_market_snapshot(['HK.800000'])
if ret == RET_OK:
    print("✅ 成功！数据如下：")
    print(data[['code', 'last_price', 'update_time']])
else:
    print("❌ 连接失败：", data)

quote_ctx.close()
