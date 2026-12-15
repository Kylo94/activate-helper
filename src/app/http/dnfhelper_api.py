"""DNF 助手主站（api.dnfhelper.qq.com）的业务接口。

编年史的"浏览/圈子详情"类任务（taskType=1）不是靠 yoyo 的 actionreport
点亮，而是靠服务端把"真实的业务访问行为"关联到任务：

- 043 浏览内容 → ``/report/reportexposure``（mode=info_click/info_exposure）
- 045 圈子详情 → ``/moment/detail``（momentId）
- 047 话题详情 → 同样走 moment/topic 详情

这些接口走助手主站域名，参数与 yoyo 的签名体系不同：明文表单 +
``Gh-Header`` 标识（版本-渠道-游戏-版本码-用户ID），无需 HMAC 签名。
已用真实凭证验证明文请求返回 200/result=0。
"""

from __future__ import annotations

import time
from typing import Any

from app.http.client import HttpClient, HttpError

_DNFHELPER = "https://api.dnfhelper.qq.com/"

# 抓包时设备的固定参数；服务端不校验这些是否与实际设备一致
_DEVICE_DEFAULTS: dict[str, str] = {
    "cGzip": "1",
    "cEnableTeenMode": "0",
    "cGameId": "1006",
    "cDeviceImei": "0",
    "cDeviceScreenHeight": "2340",
    "cDeviceCPU": "arm64-v8a$",
    "cSystemVersionCode": "29",
    "cDeviceNet": "WIFI",
    "cClientVersionCode": "2104150001",
    "cChannelId": "5",
    "cDeviceMem": "113006",
    "cDeviceMac": "00-00-00-00-00-00",
    "cCurrentGameId": "10014",
    "cDeviceScreenWidth": "1080",
    "cDeviceModel": "Xiaomi MIX 3",
    "cClientVersionName": "4.15.0",
    "cSystem": "android",
    "cSystemVersionName": "10",
    "cLoginType": "qqConnect",
}


def build_headers(user_id: str) -> dict[str, str]:
    """助手主站接口的请求头（Gh-Header 格式：2-1-1006-版本码-用户ID）。"""
    return {
        "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 10; MIX 3 Build/QKQ1.190828.002)",
        "Content-Type": "application/x-www-form-urlencoded",
        "Gh-Header": f"2-1-1006-2104150001-{user_id}",
        "x-online-host": "api.dnfhelper.qq.com",
    }


def build_common(
    user_id: str, token: str, uin: str, device_id: str = "06a5abb222217f14"
) -> dict[str, str]:
    """构造助手主站接口的公共参数（明文，无需签名）。"""
    return {
        **_DEVICE_DEFAULTS,
        "userId": user_id,
        "token": token,
        "cUin": uin,
        "cDeviceId": device_id,
        "channelId": "27000721",
    }


class DnfHelperApi:
    """DNF 助手主站业务接口的轻量封装。"""

    def __init__(self, http: HttpClient, user_id: str, token: str, uin: str) -> None:
        self._http = http
        self._user_id = user_id
        self._common = build_common(user_id, token, uin)

    def _post(self, api: str, **extra: Any) -> dict[str, Any]:
        data = {**self._common, "cRand": str(int(time.time() * 1000))}
        data.update({k: str(v) for k, v in extra.items()})
        res = self._http.post_form(
            _DNFHELPER + api.lstrip("/"),
            data=data,
            headers=build_headers(self._user_id),
        )
        return res if isinstance(res, dict) else {}

    def hot_topic_list(self) -> list[dict[str, Any]]:
        """获取热门话题列表（含 momentId / iInfoId，用于浏览任务点亮）。"""
        res = self._post("moment/hottopiclist", tagId="4", gameId="1006", fromIds="")
        if res.get("result") != 0:
            return []
        data = res.get("data") or {}
        topics = data.get("list") if isinstance(data, dict) else None
        return [t for t in (topics or []) if isinstance(t, dict)]

    def moment_detail(self, moment_id: str) -> bool:
        """浏览一条圈子动态详情（点亮"进入圈子详情页"任务）。"""
        res = self._post(
            "moment/detail",
            momentId=moment_id,
            apiVersion="1",
            gameId="10014",
            roleId="0",
        )
        return res.get("result") == 0

    def report_exposure(self, info_id: str, mode: str = "info_click") -> bool:
        """上报内容曝光/点击（点亮"浏览内容"任务）。"""
        res = self._post(
            "report/reportexposure",
            mode=mode,
            infoIds=info_id,
            topicId="0",
            momentIds="",
            position="2",
        )
        return res.get("result") == 0

    def lbs_ranklist(
        self,
        game_id: str = "10014",
        role_id: str = "",
        retries: int = 3,
    ) -> tuple[bool, dict[str, Any]]:
        """访问地区排行榜（点亮"【周】查看地区排行榜"任务）。

        真机抓包：点该任务"去完成"会打开近思排行榜页并请求
        ``/near/getlbsranklist``（code=0, type=1, myCode=0, roleJobId=...）。
        roleId 用 uniqueRoleId（与 H5 URL 一致），roleJobId 服务端不强制校验。

        该请求偶发返回失败（result!=0）或抛 ``HttpError``，而点亮只需成功访问
        一次。这里内建短重试并返回最后一次响应，方便上层记录失败原因；网络
        异常转成失败响应，不打断编年史其它任务。
        """
        last: dict[str, Any] = {}
        for attempt in range(max(1, retries)):
            try:
                last = self._post(
                    "near/getlbsranklist",
                    code="0",
                    type="1",
                    gameId=game_id,
                    roleId=role_id,
                    myCode="0",
                    roleJobId="1252",
                )
            except HttpError as exc:
                last = {"result": -1, "returnMsg": str(exc)}
            if last.get("result") == 0:
                return True, last
            if attempt + 1 < retries:
                time.sleep(0.5)
        return False, last
