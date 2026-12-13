"""让守岸人说一句话，适合放进 Claude Code 的 hook 等脚本（Python 3，只用标准库，走 HTTP）。

    python say.py "要说的话"
    python say.py "字幕" --audio 回复.wav --action pet
    python say.py --audio 回复.wav --embed          # 音频以 base64 发送（程序和桌宠不在同一个文件夹体系时）

第一次运行时，桌宠会弹窗请你允许；口令保存在本文件夹的 .token-<程序名>，之后不再询问。
成功时输出请求编号并返回 0；失败时输出错误码和原因并返回 1。
"""
import argparse,json,sys
from pet_api_client import DEFAULT_PORT,ApiError,audio_fields,default_token_file,http_request


def main(argv=None):
    parser=argparse.ArgumentParser(description='让守岸人说一句话')
    parser.add_argument('text',nargs='?',default='',help='字幕（有音频时）或要显示的文字')
    parser.add_argument('--audio',help='音频文件：wav/mp3/ogg/flac/m4a/aac')
    parser.add_argument('--embed',action='store_true',help='把音频内容以 base64 发送，而不是只发路径')
    parser.add_argument('--action',default='',help='动作名，例如 pet、feed、done')
    parser.add_argument('--next',action='store_true',help='插到队列最前面（不会打断正在说的话）')
    parser.add_argument('--reply-to',default='',help='所回复消息的 id')
    parser.add_argument('--app',default='say.py',help='程序名，显示在授权弹窗里')
    parser.add_argument('--port',type=int,default=DEFAULT_PORT)
    args=parser.parse_args(argv)
    data=dict(action=args.action,reply_to=args.reply_to,priority='next' if args.next else 'queue')
    if args.audio: data.update(audio_fields(args.audio,args.embed)); data['subtitle']=args.text
    else: data['text']=args.text
    token_file=default_token_file(args.app)
    try:
        token=token_file.read_text('utf-8').strip() if token_file.is_file() else ''
        if not token:
            print('第一次使用：请在桌宠弹出的窗口里点「允许」……',file=sys.stderr)
            token=http_request('hello',dict(app=args.app),port=args.port)['token']; token_file.write_text(token,'utf-8')
        print(json.dumps(http_request('say',data,token=token,port=args.port),ensure_ascii=False)); return 0
    except ApiError as error:
        if error.code=='not_authenticated' and token_file.is_file(): token_file.unlink()  # revoked: ask again next time
        print(f'{error.code}：{error.message}',file=sys.stderr); return 1
    except OSError as error:
        print(f'连接不上桌宠（{error}）：请确认守岸人正在运行，并已在 设置 → 拓展功能 → 外部程序接口 启用接口。',file=sys.stderr); return 1


if __name__=='__main__': sys.exit(main())
