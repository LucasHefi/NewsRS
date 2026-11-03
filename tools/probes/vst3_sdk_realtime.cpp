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
 const auto reportedLatency=processor->getLatencySamples();
 std::array<float,512> inL{},inR{},outL{},outR{};
 Sample32* inChannels[]={inL.data(),inR.data()}; Sample32* outChannels[]={outL.data(),outR.data()};
 AudioBusBuffers inBus{}, outBus{}; inBus.numChannels=2; inBus.channelBuffers32=inChannels; outBus.numChannels=2; outBus.channelBuffers32=outChannels;
 ProcessData data; data.processMode=kRealtime; data.symbolicSampleSize=kSample32; data.numSamples=512; data.numInputs=1; data.numOutputs=1; data.inputs=&inBus; data.outputs=&outBus;
 double inEnergy=0,outEnergy=0,difference=0; std::array<double,2> channelEnergy{}; bool finite=true;
 std::array<std::vector<float>,2> captured; for (auto& channel : captured) channel.reserve(153600);
 double maxProcessMs=0,maxLatenessMs=0,maxDeadlineOverrunMs=0; int processingOverBudget=0,deadlineMisses=0;
 const auto origin=std::chrono::steady_clock::now();
 std::fprintf(stderr, "stage: processing\n");
 for (int block=0;block<300;++block) {
   auto scheduled=origin+std::chrono::nanoseconds(1000000000LL*512*block/48000);
   std::this_thread::sleep_until(scheduled);
   auto actual=std::chrono::steady_clock::now();
   maxLatenessMs=std::max(maxLatenessMs,std::chrono::duration<double,std::milli>(actual-scheduled).count());
   for (int i=0;i<512;++i) {
     auto pos=block*512+i;
     inL[i]=.7f*std::sin(float(2*3.141592653589793*440*pos/48000.));
     inR[i]=.7f*std::sin(float(2*3.141592653589793*660*pos/48000.));
     outL[i]=outR[i]=0; inEnergy+=double(inL[i])*inL[i]+double(inR[i])*inR[i];
   }
   inBus.silenceFlags=0; outBus.silenceFlags=0;
   auto processStart=std::chrono::steady_clock::now();
   if (processor->process(data)!=kResultOk) { std::fprintf(stderr,"processing failed\n"); return 15; }
   auto finished=std::chrono::steady_clock::now();
   auto deadline=origin+std::chrono::nanoseconds(1000000000LL*512*(block+1)/48000);
   double overrun=std::chrono::duration<double,std::milli>(finished-deadline).count();
   if (overrun>0) { ++deadlineMisses; maxDeadlineOverrunMs=std::max(maxDeadlineOverrunMs,overrun); }
   double elapsed=std::chrono::duration<double,std::milli>(finished-processStart).count();
   maxProcessMs=std::max(maxProcessMs,elapsed); if (elapsed>512000.0/48000.0) ++processingOverBudget;
   for(int i=0;i<512;++i) for (int ch=0;ch<2;++ch) { float x=ch?inR[i]:inL[i], y=ch?outR[i]:outL[i]; finite &= std::isfinite(y); channelEnergy[ch]+=double(y)*y; outEnergy+=double(y)*y; difference+=double(y-x)*(y-x); captured[ch].push_back(y); }
 }
 auto magnitude=[](const std::vector<float>& samples, double hz) {
   double re=0,im=0;
   for (size_t i=0;i<samples.size();++i) { double phase=2*3.141592653589793*hz*i/48000.; re+=samples[i]*std::cos(phase); im+=samples[i]*std::sin(phase); }
   return std::hypot(re,im);
 };
 double leftRatio=magnitude(captured[0],440)/std::max(magnitude(captured[0],660),1e-12);
 double rightRatio=magnitude(captured[1],660)/std::max(magnitude(captured[1],440),1e-12);
 std::fprintf(stderr, "stage: cleanup\n");
 guard.close(); processor=nullptr; component=nullptr; factory.setHostContext(nullptr); host=nullptr; module.reset();
 std::fprintf(stderr, "stage: finished\n");
 std::printf("{\"audio_classes\":%d,\"selected_index\":%d,\"class_id\":\"647370206B31732020202020756E7363\",\"invalid_class_rejected\":true,\"set_processing_result\":%d,\"inputs\":2,\"outputs\":2,\"frames\":153600,\"finite\":%s,\"input_energy\":%.6f,\"output_energy\":%.6f,\"channel_energy\":[%.6f,%.6f],\"difference_energy\":%.6f,\"channel_frequency_ratios\":[%.3f,%.3f],\"plugin_reported_latency_frames\":%u,\"max_process_ms\":%.4f,\"max_schedule_lateness_ms\":%.4f,\"process_over_block_budget\":%d,\"deadline_misses\":%d,\"max_deadline_overrun_ms\":%.4f}\n",audioClasses,index,processingResult,finite?"true":"false",inEnergy,outEnergy,channelEnergy[0],channelEnergy[1],difference,leftRatio,rightRatio,reportedLatency,maxProcessMs,maxLatenessMs,processingOverBudget,deadlineMisses,maxDeadlineOverrunMs);
 return finite && channelEnergy[0]>0 && channelEnergy[1]>0 && difference>0 && leftRatio>3 && rightRatio>3 ? 0 : 16;
}
