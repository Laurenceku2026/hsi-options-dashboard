from futu import *

# 1. 连接本地正在运行的 OpenD (默认端口11111)
quote_ctx = OpenQuoteContext(host='127.0.0.1', port=11111)

# 2. 随便获取一下恒指（HK.800000）的实时行情测试连通性
ret, data = quote_ctx.get_market_snapshot(['HK.800000'])

if ret == RET_OK:
    print("✅ 成功连上 OpenD！数据如下：")
    print(data[['code', 'update_time', 'last_price']])
else:
    print("❌ 连接失败，请检查 OpenD 是否在运行。错误信息：", data)

# 3. 关闭连接
quote_ctx.close()
