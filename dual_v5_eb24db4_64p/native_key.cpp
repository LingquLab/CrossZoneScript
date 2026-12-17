#include <fstream>
#include <iterator>
#include <string>
#include <deep_jit/utils/parser.hpp>
extern "C" const char* native_key(const char* source_path,const char* include_dir,const char* sig,const char* version,const char* linker_version,const char* cf,const char* lf){
 static std::string result;std::ifstream file(source_path);std::string code{std::istreambuf_iterator<char>(file),std::istreambuf_iterator<char>()};
 deep_jit::Parser parser({include_dir},{"deep_gemm/"});
 auto compiler=deep_jit::hash::FNV1a().update(version).update(linker_version).get_hex_digest();
 result=deep_jit::hash::FNV1a().update(sig).update(compiler).update(cf).update(lf).update("").update(parser.parse_into_hash(code)).get_hex_digest();return result.c_str();
}
