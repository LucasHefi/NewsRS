#include "public.sdk/source/vst/hosting/module.h"
#include "public.sdk/source/vst/hosting/hostclasses.h"
#include "pluginterfaces/vst/ivstcomponent.h"
#include "pluginterfaces/vst/ivstaudioprocessor.h"
#include "pluginterfaces/vst/vstspeaker.h"
#include <array>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <string>
#include <thread>
#include <vector>

using namespace Steinberg;
using namespace Steinberg::Vst;
using namespace VST3;
using namespace VST3::Hosting;

struct ComponentGuard {
 IComponent* component;
 IAudioProcessor* processor = nullptr;
 bool active = false;
 bool processingCalled = false;
 ~ComponentGuard() { close(); }
 void close() {
   if (processingCalled && processor) processor->setProcessing(false);
   processingCalled = false;
   if (active) component->setActive(false);
   active = false;
   if (component) component->terminate();
   component = nullptr;
 }
};

#include <cstdint>
#include <unistd.h>
#include <atomic>
#include <cstring>
#include <cstdlib>
#include <fcntl.h>

extern "C" {
struct _jack_client; struct _jack_port;
using jack_client_t = _jack_client; using jack_port_t = _jack_port;
using jack_nframes_t = uint32_t;
jack_client_t* jack_client_open(const char*, int, unsigned int*, ...);
int jack_client_close(jack_client_t*);
jack_nframes_t jack_get_sample_rate(jack_client_t*);
jack_nframes_t jack_get_buffer_size(jack_client_t*);
jack_port_t* jack_port_register(jack_client_t*, const char*, const char*, unsigned long, unsigned long);
void* jack_port_get_buffer(jack_port_t*, jack_nframes_t);
int jack_set_process_callback(jack_client_t*, int (*)(jack_nframes_t, void*), void*);
int jack_activate(jack_client_t*);
}
struct JackContext { IAudioProcessor* processor; jack_port_t* in[2]; jack_port_t* out[2]; int heartbeat; };
static int process_jack(jack_nframes_t frames, void* opaque) {
 auto& context=*static_cast<JackContext*>(opaque);
 if (frames!=512) return 1;
 Sample32* in[]={static_cast<Sample32*>(jack_port_get_buffer(context.in[0],frames)), static_cast<Sample32*>(jack_port_get_buffer(context.in[1],frames))};
 Sample32* out[]={static_cast<Sample32*>(jack_port_get_buffer(context.out[0],frames)), static_cast<Sample32*>(jack_port_get_buffer(context.out[1],frames))};
 if (!in[0] || !in[1] || !out[0] || !out[1]) return 1;
 AudioBusBuffers input{},output{};input.numChannels=2;input.channelBuffers32=in;output.numChannels=2;output.channelBuffers32=out;
 ProcessData data{};data.processMode=kRealtime;data.symbolicSampleSize=kSample32;data.numSamples=frames;data.numInputs=1;data.numOutputs=1;data.inputs=&input;data.outputs=&output;
 if (context.processor->process(data)!=kResultOk) { std::memset(out[0],0,frames*sizeof(Sample32)); std::memset(out[1],0,frames*sizeof(Sample32)); return 1; }
 if (context.heartbeat>=0) { uint64_t one=1; if (write(context.heartbeat,&one,sizeof(one))!=sizeof(one)) return 1; }
 return 0;
}

int main(int argc, char** argv) {
 if (argc != 2) return 2;
 std::string error;
 std::fprintf(stderr, "stage: module\n");
 auto module = Module::create(argv[1], error);
 if (!module) { std::fprintf(stderr,"module_error: %s\n",error.c_str()); return 3; }
 auto& factory = module->getFactory();
 const auto wanted = UID::fromString(std::string("647370206B31732020202020756E7363"));
 const auto incorrect = UID::fromString(std::string("647370206B31732020202020756E7362"));
 if (!wanted || !incorrect) return 4;
 const auto classes = factory.classInfos();
 int audioClasses=0, matching=0, index=-1, first=-1;
 for (const auto& entry: classes) {
   if (entry.category() != kVstAudioEffectClass) continue;
   if (first < 0) first=audioClasses;
   if (entry.ID() == *wanted && entry.name() == "Compressor Stereo") { index=audioClasses; ++matching; }
   ++audioClasses;
 }
 if (matching != 1 || index <= first) { std::fprintf(stderr,"bad catalog %d %d\n",audioClasses,matching); return 5; }
 std::fprintf(stderr, "stage: host\n");
 auto host = owned(new HostApplication());
 factory.setHostContext(host);
 auto wrong = factory.createInstance<IComponent>(*incorrect);
 if (wrong) { std::fprintf(stderr,"unexpected class accepted\n"); return 6; }
 std::fprintf(stderr, "stage: create\n");
 auto component = factory.createInstance<IComponent>(*wanted);
 if (!component) { std::fprintf(stderr,"component not created\n"); return 7; }
 std::fprintf(stderr, "stage: initialize\n");
 if (component->initialize(host) != kResultOk) { std::fprintf(stderr,"initialize failed\n"); return 8; }
 std::fprintf(stderr, "stage: processor\n");
 ComponentGuard guard{component};
 FUnknownPtr<IAudioProcessor> processor(component);
 guard.processor=processor;
 if (!processor) { std::fprintf(stderr,"processor unavailable\n"); return 9; }
 auto inputs=component->getBusCount(kAudio,kInput), outputs=component->getBusCount(kAudio,kOutput);
 if (inputs != 1 || outputs != 1) { std::fprintf(stderr,"unexpected busses: %d %d\n",inputs,outputs); return 10; }
 SpeakerArrangement inArrangement = SpeakerArr::kStereo, outArrangement = SpeakerArr::kStereo;
 if (processor->setBusArrangements(&inArrangement,1,&outArrangement,1) != kResultOk) { std::fprintf(stderr,"arrangement failed\n"); return 11; }
 BusInfo inInfo{}, outInfo{};
 if (component->getBusInfo(kAudio,kInput,0,inInfo)!=kResultOk || component->getBusInfo(kAudio,kOutput,0,outInfo)!=kResultOk || inInfo.channelCount!=2 || outInfo.channelCount!=2) return 12;
 if (component->activateBus(kAudio,kInput,0,true)!=kResultOk || component->activateBus(kAudio,kOutput,0,true)!=kResultOk) return 13;
 std::fprintf(stderr, "stage: setup\n");
 ProcessSetup setup{kRealtime,kSample32,512,48000.0};
 auto setupResult=processor->setupProcessing(setup); std::fprintf(stderr,"setup_result %d\n",setupResult);
 if (setupResult!=kResultOk) return 14;
 auto activeResult=component->setActive(true); std::fprintf(stderr,"active_result %d\n",activeResult);
 if (activeResult!=kResultOk) return 14;
 guard.active=true;
 guard.processingCalled=true;
 auto processingResult=processor->setProcessing(true); std::fprintf(stderr,"processing_result %d\n",processingResult);
 if (processingResult!=kResultOk && processingResult!=kNotImplemented) return 14;
 unsigned int status=0;
 int heartbeat=-1;
 if (const char* text=std::getenv("NEWSRS_TEST_HEARTBEAT_FD")) {
   char* end=nullptr; long value=std::strtol(text,&end,10);
   if (!*text || *end || value<3 || value>100000) return 19;
   int flags=fcntl(int(value),F_GETFL); if (flags<0 || !(flags&O_NONBLOCK)) return 19;
   heartbeat=int(value);
 }
 auto* jack=jack_client_open("NewsRS_SDK_VST",1,&status);
 if (!jack || jack_get_sample_rate(jack)!=48000 || jack_get_buffer_size(jack)!=512) return 17;
 constexpr const char* type="32 bit float mono audio";
 JackContext ctx{processor,{jack_port_register(jack,"input_1",type,1,0),jack_port_register(jack,"input_2",type,1,0)},
                     {jack_port_register(jack,"output_1",type,2,0),jack_port_register(jack,"output_2",type,2,0)},heartbeat};
 if (!ctx.in[0] || !ctx.in[1] || !ctx.out[0] || !ctx.out[1] || jack_set_process_callback(jack,process_jack,&ctx) || jack_activate(jack)) return 18;
 std::printf("READY %d\n",int(getpid()));std::fflush(stdout);
 for (;;) pause();
}
