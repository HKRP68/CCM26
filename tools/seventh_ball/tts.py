import numpy as np, onnxruntime as ort, re, json, sys, wave
import espeakng_loader
from phonemizer.backend.espeak.wrapper import EspeakWrapper
EspeakWrapper.set_library(espeakng_loader.get_library_path()); EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
from phonemizer import phonemize
S=__import__('os').environ['SEVENTH_BALL_WORK']+'/'
pad='$';punct=';:,.!?¡¿—…"«»“” ';letters='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'
ipa="ɑɐɒæɓʙβɔɕçɗɖðʤəɘɚɛɜɝɞɟʄɡɠɢʛɦɧħɥʜɨɪʝɭɬɫɮʟɱɯɰŋɳɲɴøɵɸθœɶʘɹɺɾɻʀʁɽʂʃʈʧʉʊʋⱱʌɣɤʍχʎʏʑʐʒʔʡʕʢǀǁǂǃˈˌːˑʼʴʰʱʲʷˠˤ˞↓↑→↗↘'̩'ᵻ"
V={c:i for i,c in enumerate([pad]+list(punct)+list(letters)+list(ipa))}
sess=ort.InferenceSession(S+'kokoro.onnx')
def say(text,voice='bm_george',speed=1.0,mix=None):
    ph=phonemize(text,language='en-gb' if voice[0]=='b' else 'en-us',backend='espeak',preserve_punctuation=True,with_stress=True,strip=True)
    ph=ph.replace('ʲ','j').replace('r','ɹ').replace('x','k').replace('ɬ','l')
    t=[V[c] for c in ph if c in V]
    st=lambda v:np.fromfile(S+f'npm/kjs/package/voices/{v}.bin',np.float32).reshape(-1,1,256)[len(t)]
    s=st(voice)
    if mix: s=s*(1-mix[1])+st(mix[0])*mix[1]
    a=sess.run(None,{'input_ids':np.array([[0]+t+[0]],np.int64),'style':s,'speed':np.array([speed],np.float32)})[0].ravel()
    return a
def save(a,p,sr=24000):
    w=wave.open(p,'wb');w.setnchannels(1);w.setsampwidth(2);w.setframerate(sr);w.writeframes((np.clip(a,-1,1)*32767).astype('<i2').tobytes());w.close()
if __name__=='__main__':
    print([i.name for i in sess.get_inputs()])
    for v in ['bm_george','bm_fable','bm_lewis','bm_daniel','am_fenrir']:
        a=say("Darren Sammy! You absolute legend! Jaipur have done the impossible!",v,1.05);print(v,len(a)/24000,abs(a).max(), np.sqrt((a**2).mean()));save(a,S+f't_{v}.wav')
