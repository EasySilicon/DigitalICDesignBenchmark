---
doc_id: DOC-TIMING
status: active
authority: normative
owner: rtl-team
---

# 时序与握手

## 协议、复位与进度 {#T01}
<!-- ndf: kind=requirement modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

### 时钟、复位、背压

全部操作使用 `clk` 上升沿。每一路的 `valid && ready` 表示本拍成交。各发送方在未成交时保持 valid 和全部载荷。低有效异步复位取消全部在途请求和响应，把可见存储恢复为全零，两个 bank 的仲裁偏好恢复为请求方 0，巡检地址恢复为 0。复位时所有 DUT valid、req_ready 和 scrub_step 均为零。


### 两路请求与响应

每个请求方最多有一个已成交但尚未交付的响应。其响应和新请求可以在同一个上升沿成交。响应最迟在请求成交后 5 拍内有效，且携带对应 tag。接收方背压不推迟 valid 首次拉高。请求方 0 的字段在向量低位，例如 `req_addr[5:0]`。请求方 1 的对应字段紧随其后。


### Bank 仲裁

地址最低位选 bank。只要各自响应槽可用，不同 bank 的两个请求同拍成交。同 bank 每拍最多成交一笔，每个 bank 单独仲裁。在两请求均可接受且冲突时选择该 bank 当前偏好的请求方。每次该 bank 成交后，偏好改为本次未选中的请求方。响应槽不可用的请求方不参与仲裁。
