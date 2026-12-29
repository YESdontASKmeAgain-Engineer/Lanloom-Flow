package com.lanloom.flow;

import java.net.*;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.util.*;

/** One session inside the paired VPN. Each epoch starts with an independent picture. */
final class UdpVideo implements Runnable {
    interface Sink {void picture(byte[] data);}
    static final int HEADER=33, CHUNK=1100, MAX=2*1024*1024;
    private final byte[] ticket=new byte[16];
    private final InetAddress address;
    private final int port;
    private final Sink sink;
    private volatile DatagramSocket socket;
    private volatile boolean closed;
    private final TreeMap<Integer,Frame> frames=new TreeMap<>();
    private int epoch,next=1,bytes;
    private long gap,requested,missing;
    private boolean waiting=true;
    private static final class Frame {
        final byte[] data;final BitSet seen=new BitSet();final boolean key;final int count;
        int got,highest=-1;long nack;final long born=System.nanoTime();
        Frame(int length,int count,boolean key){data=new byte[length];this.count=count;this.key=key;}
    }
    UdpVideo(InetAddress address,int port,String token,Sink sink)throws IOException {
        if(!token.matches("[a-f0-9]{32}")||port<1024||port>65535||
           !(LanClient.tailAddress(address.getHostAddress())||address.isLoopbackAddress()))throw new IOException("Invalid video endpoint");
        for(int i=0;i<16;i++)ticket[i]=(byte)Integer.parseInt(token.substring(2*i,2*i+2),16);
        this.address=address;this.port=port;this.sink=sink;
    }
    synchronized void config(int serial,Runnable notify){
        if(serial<=epoch||closed)return;
        notify.run();
        epoch=serial;next=1;frames.clear();bytes=0;gap=missing=requested=0;waiting=true;
        signal('S',0,null);
    }
    synchronized void close(){closed=true;DatagramSocket s=socket;if(s!=null)s.close();}
    private void write(byte[] b,int n)throws IOException {socket.send(new DatagramPacket(b,n));}
    private void signal(char kind,int seq,Frame f){
        if(closed||socket==null)return;
        ByteBuffer b=ByteBuffer.allocate(89);b.put(ticket).put((byte)kind).putInt(epoch).putInt(seq);
        if(f!=null){for(int i=0;i<f.count && b.remaining()>=2;i++)if(!f.seen.get(i))b.putShort((short)i);}
        try {write(b.array(),b.position());}catch(IOException ignored){}
    }
    private void remove(int seq){Frame f=frames.remove(seq);if(f!=null)bytes-=f.data.length;}
    private synchronized void receive(byte[] packet,int size)throws IOException {
        if(size<17 || closed)return;
        for(int i=0;i<16;i++)if(packet[i]!=ticket[i])return;
        if(size==33 && packet[16]=='C'){packet[16]='R';write(packet,33);return;}
        if(size<=HEADER||epoch==0)return;
        ByteBuffer b=ByteBuffer.wrap(packet);b.position(16);
        if(b.getInt()!=epoch)return;
        int seq=b.getInt(),flag=b.get()&255,index=b.getShort()&65535,count=b.getShort()&65535,len=b.getInt();
        if(seq<next||seq<=0||flag>1||len<=0||len>MAX||count!=(len+CHUNK-1)/CHUNK||index>=count||
           size!=HEADER+Math.min(CHUNK,len-index*CHUNK))return;
        Frame f=frames.get(seq);
        if(f==null){
            if(frames.size()>=16 || bytes+len>6*1024*1024){
                if(flag!=1)return;frames.clear();bytes=0;waiting=true;
            }
            f=new Frame(len,count,flag==1);frames.put(seq,f);bytes+=len;
        }
        if(f.data.length!=len || f.key!=(flag==1) || f.seen.get(index))return;
        System.arraycopy(packet,HEADER,f.data,index*CHUNK,size-HEADER);f.seen.set(index);f.got++;f.highest=Math.max(f.highest,index);
        if(f.got==count)signal('A',seq,null);
        drain(System.nanoTime());
    }
    private synchronized void drain(long now){
        while(!frames.isEmpty()&&!closed){
            Frame f=frames.get(next);
            if(f!=null&&f.got==f.count&&(!waiting||f.key)){
                remove(next++);waiting=false;gap=missing=0;sink.picture(f.data);continue;
            }
            // A complete independent picture supersedes every older, broken chain.
            Integer anchor=null;
            for(Map.Entry<Integer,Frame> e:frames.entrySet())if(e.getValue().key&&e.getValue().got==e.getValue().count)anchor=e.getKey();
            if(anchor!=null){while(frames.firstKey()<anchor)remove(frames.firstKey());next=anchor;gap=missing=0;continue;}
            if(gap==0)gap=now;
            if(f!=null && f.got<f.count && now-f.born>10000000L && f.nack==0 &&
                    (frames.lastKey()>next||f.highest+1==f.count||now-f.born>25000000L)){
                signal('N',next,f);f.nack=now;
            }
            if(f==null && missing==0 && now-gap>12000000L){signal('F',next,null);missing=now;}
            if(now-gap>135000000L){
                if(now-requested>250000000L){signal('K',next,null);requested=now;}
                waiting=true;gap=missing=0;
                int last=frames.lastKey();while(!frames.isEmpty()&&frames.firstKey()<=last){
                    Frame oldest=frames.firstEntry().getValue();
                    if(oldest.key && now-oldest.born<135000000L)break;
                    remove(frames.firstKey());
                }
                next=frames.isEmpty()?last+1:frames.firstKey();
            }
            return;
        }
    }
    @Override public void run(){
        int local=0;
        try(DatagramSocket s=new DatagramSocket()){
            socket=s;if(closed)return;
            String ip=address.getHostAddress();s.setReceiveBufferSize(2*1024*1024);
            if(Mesh.datagram(s,address,port))local=s.getLocalPort();
            else{
                LanClient.requirePrivateRoute(ip);s.connect(address,port);
                if(LanClient.tailAddress(ip)&&(!LanClient.tailAddress(s.getLocalAddress().getHostAddress())||LanClient.vpnCheck==null||
                   !LanClient.vpnCheck.accepts(ip,s.getLocalAddress().getHostAddress())))return;
            }
            s.setSoTimeout(16);byte[] hello=Arrays.copyOf(ticket,33);hello[16]='H';
            byte[] buf=new byte[HEADER+CHUNK+1];DatagramPacket packet=new DatagramPacket(buf,buf.length);
            long last=0;int tries=0;
            while(!closed){
                long now=System.nanoTime();
                if(tries<5 && now-last>200000000L){synchronized(this){if(epoch==0)write(hello,33);}last=now;tries++;}
                packet.setLength(buf.length);
                try{s.receive(packet);receive(buf,packet.getLength());}catch(SocketTimeoutException e){drain(System.nanoTime());}
            }
        }catch(IOException|RuntimeException ignored){ /* PC watchdog falls back to TCP */ }
        finally {closed=true;Mesh.release(local);}
    }
}
