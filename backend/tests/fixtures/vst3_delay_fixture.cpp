// Minimal synthetic VST3 effect used only to verify the NewsRS host protocol.
// Uses the externally supplied VST3 SDK; no SDK code is bundled here.
#include "pluginterfaces/vst/ivstcomponent.h"
#include "pluginterfaces/vst/ivstaudioprocessor.h"
#include "pluginterfaces/vst/vstspeaker.h"
#include "pluginterfaces/base/ipluginbase.h"
#include <array>
#include <cstdlib>
#include <cstring>
#if defined(NEWSRS_TEST_SLOW_SETUP_MS) || defined(NEWSRS_TEST_STALL_PROCESS)
#include <chrono>
#include <thread>
#endif

using namespace Steinberg;
using namespace Steinberg::Vst;

#ifndef NEWSRS_TEST_DELAY_FRAMES
#define NEWSRS_TEST_DELAY_FRAMES 513
#endif
#ifndef NEWSRS_TEST_GAIN_DIVISOR
#define NEWSRS_TEST_GAIN_DIVISOR 1
#endif
static_assert(NEWSRS_TEST_DELAY_FRAMES > 0 && NEWSRS_TEST_DELAY_FRAMES < 480000);
static_assert(NEWSRS_TEST_GAIN_DIVISOR > 0);

static const TUID ids[] = {
 {'N','R','S','T','E','S','T','L','A','T','E','N','C','Y','0','1'},
 {'N','R','S','T','E','S','T','L','A','T','E','N','C','Y','0','2'},
 {'N','R','S','T','E','S','T','L','A','T','E','N','C','Y','0','3'}
};

class Effect final : public IComponent, public IAudioProcessor {
 uint32 refs=1, position=0; int variant; bool changed=false;
#ifdef NEWSRS_TEST_FAILURE_AFTER_BLOCKS
 uint32 processed_blocks=0;
#endif
 std::array<std::array<float,NEWSRS_TEST_DELAY_FRAMES>,2> delay{};
public:
 explicit Effect(int v):variant(v) {}
 tresult PLUGIN_API queryInterface(const TUID iid,void** out) override {
  if(!out)return kInvalidArgument;
  if(FUnknownPrivate::iidEqual(iid,IAudioProcessor::iid)) *out=static_cast<IAudioProcessor*>(this);
  else if(FUnknownPrivate::iidEqual(iid,IComponent::iid) || FUnknownPrivate::iidEqual(iid,IPluginBase::iid) || FUnknownPrivate::iidEqual(iid,FUnknown::iid)) *out=static_cast<IComponent*>(this);
  else { *out=nullptr;return kNoInterface; }
  addRef();return kResultOk;
 }
 uint32 PLUGIN_API addRef() override { return ++refs; }
 uint32 PLUGIN_API release() override { const auto count=--refs;if(!count)delete this;return count; }
 tresult PLUGIN_API initialize(FUnknown*) override { return kResultOk; }
 tresult PLUGIN_API terminate() override { return kResultOk; }
 tresult PLUGIN_API getControllerClassId(TUID) override { return kNotImplemented; }
 tresult PLUGIN_API setIoMode(IoMode) override { return kResultOk; }
 int32 PLUGIN_API getBusCount(MediaType type,BusDirection) override { return type==kAudio ? 1:0; }
 tresult PLUGIN_API getBusInfo(MediaType type,BusDirection dir,int32 index,BusInfo& info) override {
  if(type!=kAudio || index!=0)return kInvalidArgument;
  info={};info.mediaType=type;info.direction=dir;info.channelCount=2;info.busType=kMain;info.flags=BusInfo::kDefaultActive;return kResultOk;
 }
 tresult PLUGIN_API getRoutingInfo(RoutingInfo&,RoutingInfo&) override { return kNotImplemented; }
 tresult PLUGIN_API activateBus(MediaType type,BusDirection,int32 index,TBool) override { return type==kAudio && index==0 ? kResultOk:kInvalidArgument; }
 tresult PLUGIN_API setActive(TBool) override { return kResultOk; }
 tresult PLUGIN_API setState(IBStream*) override { return kNotImplemented; }
 tresult PLUGIN_API getState(IBStream*) override { return kNotImplemented; }
 tresult PLUGIN_API setBusArrangements(SpeakerArrangement* in,int32 ni,SpeakerArrangement* out,int32 no) override {
  return ni==1 && no==1 && in && out && *in==SpeakerArr::kStereo && *out==SpeakerArr::kStereo ? kResultOk:kResultFalse;
 }
 tresult PLUGIN_API getBusArrangement(BusDirection,int32 index,SpeakerArrangement& out) override { if(index!=0)return kInvalidArgument;out=SpeakerArr::kStereo;return kResultOk; }
 tresult PLUGIN_API canProcessSampleSize(int32 size) override { return size==kSample32 ? kResultOk:kResultFalse; }
 uint32 PLUGIN_API getLatencySamples() override { return variant==2 ? 480001 : variant==1 && changed ? NEWSRS_TEST_DELAY_FRAMES+1:NEWSRS_TEST_DELAY_FRAMES; }
 tresult PLUGIN_API setupProcessing(ProcessSetup& setup) override {
#ifdef NEWSRS_TEST_SLOW_SETUP_MS
  std::this_thread::sleep_for(std::chrono::milliseconds(NEWSRS_TEST_SLOW_SETUP_MS));
#endif
#ifdef NEWSRS_TEST_REALTIME_ONLY
  if(setup.processMode!=kRealtime)return kResultFalse;
#endif
  return setup.symbolicSampleSize==kSample32 && setup.maxSamplesPerBlock<=512 && setup.sampleRate==48000 ? kResultOk:kResultFalse;
 }
 tresult PLUGIN_API setProcessing(TBool) override { return kResultOk; }
 tresult PLUGIN_API process(ProcessData& data) override {
#ifdef NEWSRS_TEST_REALTIME_ONLY
  if(data.processMode!=kRealtime)return kResultFalse;
#endif
  if(data.numInputs!=1 || data.numOutputs!=1 || data.numSamples<0 || data.numSamples>512 || !data.inputs || !data.outputs || data.inputs[0].numChannels!=2 || data.outputs[0].numChannels!=2)return kInvalidArgument;
#ifdef NEWSRS_TEST_FAILURE_AFTER_BLOCKS
  if(++processed_blocks == NEWSRS_TEST_FAILURE_AFTER_BLOCKS) {
#ifdef NEWSRS_TEST_STALL_PROCESS
   std::this_thread::sleep_for(std::chrono::seconds(3));
#else
   std::_Exit(71);
#endif
  }
#endif
  for(int32 i=0;i<data.numSamples;++i) {
   for(int channel=0;channel<2;++channel) { auto* in=data.inputs[0].channelBuffers32[channel];auto* out=data.outputs[0].channelBuffers32[channel];out[i]=delay[channel][position]/NEWSRS_TEST_GAIN_DIVISOR;delay[channel][position]=in[i]; }
   position=(position+1)%NEWSRS_TEST_DELAY_FRAMES;
  }
  changed=true;return kResultOk;
 }
 uint32 PLUGIN_API getTailSamples() override { return 0; }
};

class Factory final : public IPluginFactory {
public:
 tresult PLUGIN_API queryInterface(const TUID iid,void** out) override {
  if(!out)return kInvalidArgument;
  if(FUnknownPrivate::iidEqual(iid,IPluginFactory::iid) || FUnknownPrivate::iidEqual(iid,FUnknown::iid)) { *out=static_cast<IPluginFactory*>(this);return kResultOk; }
  *out=nullptr;return kNoInterface;
 }
 uint32 PLUGIN_API addRef() override { return 1; }
 uint32 PLUGIN_API release() override { return 1; }
 tresult PLUGIN_API getFactoryInfo(PFactoryInfo* info) override { if(!info)return kInvalidArgument;*info=PFactoryInfo("NewsRS synthetic test","", "",0);return kResultOk; }
 int32 PLUGIN_API countClasses() override { return 3; }
 tresult PLUGIN_API getClassInfo(int32 index,PClassInfo* info) override {
  if(index<0 || index>=3 || !info)return kInvalidArgument;
  static const char* names[]={"Synthetic fixed delay","Synthetic changing delay","Synthetic excessive delay"};
  *info=PClassInfo(ids[index],PClassInfo::kManyInstances,kVstAudioEffectClass,names[index]);return kResultOk;
 }
 tresult PLUGIN_API createInstance(FIDString cid,FIDString iid,void** out) override {
  if(!out)return kInvalidArgument;*out=nullptr;
  for(int i=0;i<3;++i)if(FUnknownPrivate::iidEqual(cid,ids[i])) { auto* effect=new Effect(i);auto result=effect->queryInterface(iid,out);effect->release();return result; }
  return kNoInterface;
 }
};

#ifdef _WIN32
extern "C" __declspec(dllexport) bool InitDll() { return true; }
extern "C" __declspec(dllexport) bool ExitDll() { return true; }
extern "C" __declspec(dllexport) IPluginFactory* GetPluginFactory() { static Factory factory;return &factory; }
#else
extern "C" __attribute__((visibility("default"))) bool ModuleEntry(void*) { return true; }
extern "C" __attribute__((visibility("default"))) bool ModuleExit() { return true; }
extern "C" __attribute__((visibility("default"))) IPluginFactory* GetPluginFactory() { static Factory factory;return &factory; }
#endif
