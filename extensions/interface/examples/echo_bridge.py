"""外部程序接口的最小示例（规范见 docs/external-interface.md）：把你对守岸人说的话原样回复。

    python echo_bridge.py [--port 47920]

连接桌宠的 WebSocket 接口，收到 message 事件（你在打字输入框里发的话，或以唤醒词开头的语音）后，
对 command 为空（指令表没有处理）的消息发一个 say 请求：“你说的是：<原文>”，reply_to 填该消息的 id。
把 answer() 换成自己的逻辑即可接入聊天模型和语音合成（例如 GPT-SoVITS）：
返回 {"audio_path": 音频路径, "subtitle": 回复文本, "action": 动作名, "reply_to": 消息 id}。只使用 Python 标准库。
"""
import argparse,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
from pet_api_client import DEFAULT_PORT,PetClient

# 消息中出现这些词时选择对应的动作（动作名见文档）。
ACTIONS={'累':'feed','困':'idle','开心':'pet','晚安':'unknown'}


def answer(message):
    """message：message 事件的 data。返回一个 say 请求（dict），返回 None 表示不回复。"""
    text=message['text']
    action=next((a for word,a in ACTIONS.items() if word in text),'')
    return dict(reply_to=message['id'],text=f'你说的是：{text}',action=action)


def main(argv=None):
    parser=argparse.ArgumentParser(description='把你对守岸人说的话原样回复'); parser.add_argument('--port',type=int,default=DEFAULT_PORT)
    args=parser.parse_args(argv)
    pet=PetClient('复读机示例',port=args.port)
    print('已连接，正在等待消息（Ctrl+C 结束）')
    for event in pet.events():
        if event['name']=='message' and not event['data']['command']:
            request=answer(event['data'])
            if request: print('已提交：',pet.say(**request))


if __name__=='__main__': main()
