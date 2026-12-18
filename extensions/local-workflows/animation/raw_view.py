from PIL import Image,ImageDraw,ImageFont
import numpy as np,sys,subprocess as sp
j=np.load('delivery/04_Motion.npz')['posed_joints']
w,h=1152,648
proc=sp.Popen([sys.argv[1],'-loglevel','error','-y','-f','rawvideo','-s','1152x648','-pix_fmt','rgb24','-r','30','-i','-','-c:v','libx264','-crf','18','-threads','4','-pix_fmt','yuv420p','-movflags','+faststart','delivery/01_Kimodo_Raw.mp4'],stdin=sp.PIPE)
def font(n):return ImageFont.truetype('C:/Windows/Fonts/bahnschrift.ttf',n)
big,small,mid=font(32),font(16),font(22)
bg=Image.new('RGB',(w,h),'#101d28');d=ImageDraw.Draw(bg)
def txt(p,s,f=small,c='#a0b9c7'):d.text(p,s,font=f,fill=c)
txt((42,28),'KIMODO    /    TEXT MOTION',big,'#f6eee0');txt((837,39),'SOMA-RP v1.2   /   LLAMA 3   /   30 FPS')
d.line((42,88,1110,88),'#354957',2)
for x in range(54,1100,52):d.line((x,137,x,519),'#192c3a')
for y in range(155,520,52):d.line((42,y,1110,y),'#192c3a')
d.line((42,519,1110,519),'#597380',2);txt((42,106),'SIDE     /     Y  Z');txt((886,106),'FRONT     /     X  Y')
d.line((835,111,835,540),'#354957')
txt((42,567),'RAW JOINTS',mid,'#f6eee0')
links=[([0,1,2,3,4,5,6,7],'#e9e5db'),([4,11,12,13,14,28],'#61dfd4'),([4,39,40,41,42,56],'#ff9767'),([0,67,68,69,70,71],'#61dfd4'),([0,72,73,74,75,76],'#ff9767')]
for t,q in enumerate(j):
 im=bg.copy();d=ImageDraw.Draw(im)
 for u,scale,offset in [(2,143,100),(0,173,973)]:
  pts=[(round(offset+x[u]*scale),round(519-x[1]*scale)) for x in q]
  for li,col in links:
   d.line([pts[k] for k in li],col,6,joint='curve')
   for k in li:
    x,y=pts[k];d.ellipse((x-5,y-5,x+5,y+5),col,'#101d28',1)
  x,y=pts[6];d.ellipse((x-13,y-16,x+13,y+13),outline='#fff1d8',width=3)
 txt((897,568),f'{t/30:05.2f} s     {t+1:03d} / 324',mid,'#f6eee0')
 d.line((42,613,1110,613),'#354957',4);d.line((42,613,42+1068*(t+1)/324,613),'#61dfd4',4)
 proc.stdin.write(im.tobytes())
proc.stdin.close();assert proc.wait()==0

