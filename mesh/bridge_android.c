#include <jni.h>
#include <stdlib.h>
#include <string.h>
extern char *meshCommand(char *);
JNIEXPORT jbyteArray JNICALL Java_com_lanloom_flow_Mesh_invoke(JNIEnv *env,jclass clazz,jbyteArray message){
    if (!message) return NULL;
    jsize len=(*env)->GetArrayLength(env,message);
    if(len<=0||len>131072)return NULL;
    char *raw=calloc((size_t)len+1,1);if(!raw)return NULL;
    (*env)->GetByteArrayRegion(env,message,0,len,(jbyte*)raw);
    if ((*env)->ExceptionCheck(env)) {free(raw);return NULL;}
    char *data=meshCommand(raw);free(raw);if(!data)return NULL;
    size_t size=strlen(data);if(size>262144){free(data);return NULL;}
    jsize n=(jsize)size;jbyteArray ret=(*env)->NewByteArray(env,n);
    if(ret)(*env)->SetByteArrayRegion(env,ret,0,n,(jbyte*)data);
    free(data);return ret;
}
