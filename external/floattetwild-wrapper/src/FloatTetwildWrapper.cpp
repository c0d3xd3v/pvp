#include "FloatTetwildWrapper.h"

#include <tbb/global_control.h>
#include <atomic>
#include <chrono>
#include <limits>
#include <mutex>
#include <thread>
#include <memory>
#include <iostream>
#include <numeric>
#include <set>
#include <array>
#include <algorithm>

#include <floattetwild/AABBWrapper.h>
#include <floattetwild/FloatTetDelaunay.h>
#include <floattetwild/LocalOperations.h>
#include <floattetwild/MeshImprovement.h>
#include <floattetwild/Simplification.h>
#include <floattetwild/Statistics.h>
#include <floattetwild/TriangleInsertion.h>
#include <floattetwild/CSGTreeParser.hpp>
#include <floattetwild/Mesh.hpp>
#include <floattetwild/MeshIO.hpp>
#include <floattetwild/Logger.hpp>
#include <floattetwild/MshLoader.h>
#include <floattetwild/Predicates.hpp>

#include <igl/remove_unreferenced.h>
#include <igl/write_triangle_mesh.h>

#include <geogram/basic/command_line.h>
#include <geogram/basic/command_line_args.h>
#include <geogram/basic/common.h>
#include <geogram/mesh/mesh.h>


void get_boundary_surface_indices(floatTetWild::Mesh& mesh, Eigen::MatrixXi& F) {
    using namespace floatTetWild;

    auto &tets = mesh.tets;
    auto &tet_vertices = mesh.tet_vertices;

    std::vector<std::array<int, 5>> faces;
    for (int i=0;i<tets.size();i++) {
        auto &t = tets[i];
        if (t.is_removed)
            continue;
        for (int j = 0; j < 4; j++) {
            std::array<int, 3> f = {{t[(j + 1) % 4], t[(j + 2) % 4], t[(j + 3) % 4]}};
            std::sort(f.begin(), f.end());
            faces.push_back({{f[0], f[1], f[2], i, j}});
        }
    }
    std::sort(faces.begin(), faces.end(), [](const std::array<int, 5>& a, const std::array<int, 5>& b){
        return std::make_tuple(a[0], a[1], a[2]) < std::make_tuple(b[0], b[1], b[2]);
    });
    if (faces.empty())
        return;
    //
    std::vector<std::array<int, 3>> b_faces;
    bool is_boundary = true;
    for (int i = 0; i < faces.size() - 1; i++) {
        if (std::make_tuple(faces[i][0], faces[i][1], faces[i][2])
            == std::make_tuple(faces[i + 1][0], faces[i + 1][1], faces[i + 1][2])) {
            is_boundary = false;
            } else {
                if (is_boundary) {
                    b_faces.push_back({{faces[i][0], faces[i][1], faces[i][2]}});
                    bool is_inv = is_inverted(tet_vertices[tets[faces[i][3]][faces[i][4]]],
                                              tet_vertices[faces[i][0]],
                                              tet_vertices[faces[i][1]],
                                              tet_vertices[faces[i][2]]);
                    if (!is_inv)
                        std::swap(b_faces.back()[1], b_faces.back()[2]);
                }
                is_boundary = true;
            }
    }
    if (is_boundary) {
        b_faces.push_back({{faces.back()[0], faces.back()[1], faces.back()[2]}});
        bool is_inv = is_inverted(tet_vertices[tets[faces.back()[3]][faces.back()[4]]],
                                  tet_vertices[faces.back()[0]],
                                  tet_vertices[faces.back()[1]],
                                  tet_vertices[faces.back()[2]]);
        if(!is_inv)
            std::swap(b_faces.back()[1], b_faces.back()[2]);
    }

    std::vector<int> b_v_ids;
    for (int i = 0; i < b_faces.size(); i++) {
        for (int j = 0; j < 3; j++) {
            b_v_ids.push_back(b_faces[i][j]);
        }
    }
    vector_unique(b_v_ids);

    //V.resize(b_v_ids.size(), 3);
    F.resize(b_faces.size(), 3);
    /*
     *   std::map<int, int> map_v_ids;
     *   for (int i = 0; i < b_v_ids.size(); i++) {
     *       map_v_ids[b_v_ids[i]] = i;
     *       V.row(i) = tet_vertices[b_v_ids[i]].pos;
}
*/
    for (int i = 0; i < b_faces.size(); i++) {
        F.row(i) << b_faces[i][0], b_faces[i][1], b_faces[i][2];
    }
}

class FTetWildWrapperImpl {
public:
    GEO::Mesh* input_mesh = nullptr;
    floatTetWild::Mesh* mesh = nullptr;
    floatTetWild::AABBWrapper* tree = nullptr;
    std::vector<Eigen::Matrix<Scalar, 3, 1>> points;
    std::vector<Eigen::Matrix<int, 3, 1>> faces;
    std::vector<int> input_tags;

    bool skip_simplify = false;
    bool disable_filtering = false;
    bool nobinary = false;
    bool nocolor = false;
    bool export_raw = false;

    double stop_energy;
    int max_its = 80;
    int post_passes = 0;
    // Outcome of the last tetrahedralize() (see FTetWildWrapper::RunStats)
    FTetWildWrapper::RunStats stats;
    double ideal_edge_length_rel;
    double eps_rel;

    // Sizing field (background tet mesh), flattened as fTetWild stores it
    bool has_sizing_field = false;
    Eigen::VectorXd sizing_V, sizing_values;
    Eigen::VectorXi sizing_T;

    // Tet vertex id -> index in the nodes of the last getSurfaceIndices (-1 = dropped)
    std::vector<int> output_index;

    static bool is_initialized;
    std::unique_ptr<tbb::global_control> scheduler;

    FTetWildWrapper::ProgressCallback progress_cb;
    std::mutex progress_mutex;
    std::chrono::steady_clock::time_point last_emit;
    std::atomic<bool> cancel_requested{false};

    // Max emit rate ~10 Hz; stage changes always pass through.
    // max_energy / v_num / t_num default to NaN / -1 — only the optimization
    // loop knows them.
    //
    // Also the cooperative-cancel checkpoint: if cancel_requested is set,
    // throw Cancelled. fTetWild calls progress_callback at the top of each
    // optimizer iteration (outside its TBB parallel regions) and the wrapper
    // also calls emit_progress between its own stages, so the exception
    // always unwinds on a single thread.
    void emit_progress(const std::string& stage, int it, int total, bool force,
                       double max_energy = std::numeric_limits<double>::quiet_NaN(),
                       int v_num = -1, int t_num = -1) {
        if (cancel_requested.load(std::memory_order_acquire))
            throw FTetWildWrapper::Cancelled();
        if (!progress_cb)
            return;
        std::lock_guard<std::mutex> lk(progress_mutex);
        auto now = std::chrono::steady_clock::now();
        if (!force && std::chrono::duration_cast<std::chrono::milliseconds>(
                          now - last_emit).count() < 100)
            return;
        last_emit = now;
        progress_cb(stage, it, total, max_energy, v_num, t_num);
    }

    FTetWildWrapperImpl(double stop_energy, double ideal_edge_length_rel, double eps_rel)
    : stop_energy(stop_energy), ideal_edge_length_rel(ideal_edge_length_rel), eps_rel(eps_rel) {
        init();
    }

    ~FTetWildWrapperImpl() {
        delete mesh;
        delete tree;
        delete input_mesh;
    }

    void init() {
        if (!is_initialized) {
            GEO::initialize();
            GEO::CmdLine::import_arg_group("standard");
            GEO::CmdLine::import_arg_group("pre");
            GEO::CmdLine::import_arg_group("algo");
            is_initialized = true;
        }

        #ifndef WIN32
        setenv("GEO_NO_SIGNAL_HANDLER", "1", 1);
        #endif

        unsigned int num_threads = std::max(1u, std::thread::hardware_concurrency());
        scheduler = std::make_unique<tbb::global_control>(
            tbb::global_control::max_allowed_parallelism, num_threads);
    }

    void loadMeshGeometry(const Eigen::MatrixXd &nodes, const Eigen::MatrixXi &tris,
                          const Eigen::VectorXi &tags) {
        emit_progress("preprocessing", 0, 0, true);
        delete mesh;
        mesh = new floatTetWild::Mesh();
        mesh->params.stop_energy = stop_energy;
        mesh->params.max_its = max_its;
        mesh->params.ideal_edge_length_rel = ideal_edge_length_rel;
        mesh->params.eps_rel = eps_rel;
        mesh->params.disable_filtering = disable_filtering;
        // Cancel checkpoints inside fTetWild's long loops (simplification,
        // triangle insertion, every collapse/split/swap): without them a
        // request waited for the end of the stage, minutes on large inputs.
        mesh->params.cancel_check = [this] {
            if (cancel_requested.load(std::memory_order_acquire))
                throw FTetWildWrapper::Cancelled();
        };
        if (has_sizing_field) {
            mesh->params.apply_sizing_field = true;
            mesh->params.V_sizing_field = sizing_V;
            mesh->params.T_sizing_field = sizing_T;
            mesh->params.values_sizing_field = sizing_values;
        }
        output_index.clear();

        points.clear();
        faces.clear();

        for(int i = 0; i < nodes.rows(); i++)
            points.emplace_back(nodes.row(i).cast<Scalar>());

        for(int i = 0; i < tris.rows(); i++)
            faces.emplace_back(tris.row(i));

        delete input_mesh;
        input_mesh = new GEO::Mesh();
        // load_mesh reorders the faces (Morton order) and carries `flags`
        // along as a facet attribute — so the tags go in as flags.
        std::vector<int> flags;
        if (tags.size() == (Eigen::Index)faces.size())
            flags.assign(tags.data(), tags.data() + tags.size());
        floatTetWild::MeshIO::load_mesh(points, faces, *input_mesh, flags);

        delete tree;
        tree = new floatTetWild::AABBWrapper(*input_mesh);

        auto& params = mesh->params;
        if (!params.init(tree->get_sf_diag()))
            std::cout << "Initialization failed" << std::endl;

        if (flags.size() == faces.size())
            input_tags = flags;
        else
            input_tags.assign(faces.size(), 0);
        floatTetWild::simplify(points, faces, input_tags, *tree, params, skip_simplify);
        tree->init_b_mesh_and_tree(points, faces, *mesh);
    }

    void tetrahedralize() {
        // Hand our throttled dispatcher into fTetWild for the inner opt loop.
        if (progress_cb) {
            mesh->params.progress_callback =
                [this](const std::string& stage, int it, int total,
                       double max_energy, int v_num, int t_num) {
                    emit_progress(stage, it, total, false, max_energy, v_num, t_num);
                };
        }

        std::vector<bool> is_face_inserted(faces.size(), false);
        emit_progress("tetrahedralizing", 0, 0, true);
        floatTetWild::FloatTetDelaunay::tetrahedralize(points, faces, *tree, *mesh, is_face_inserted);
        emit_progress("inserting", 0, 0, true);
        floatTetWild::insert_triangles(points, faces, input_tags, *mesh, is_face_inserted, *tree, false);
        emit_progress("optimizing", 0, mesh->params.max_its, true);
        floatTetWild::optimization(points, faces, input_tags, is_face_inserted, *mesh, *tree, {{1,1,1,1}});
        stats = {};
        stats.stop_reason = mesh->params.opt_stop_reason;
        stats.iterations = mesh->params.opt_iterations;
        stats.max_iterations = mesh->params.max_its;
        stats.stop_energy = mesh->params.stop_energy;
        stats.max_energy = mesh->get_max_energy();      // whole box, what the stop test sees
        emit_progress("correcting surface", 0, 0, true);
        floatTetWild::correct_tracked_surface_orientation(*mesh, *tree);

        auto& params = mesh->params;
        if (params.smooth_open_boundary) {
            emit_progress("smoothing boundary", 0, 0, true);
            floatTetWild::smooth_open_boundary(*mesh, *tree);
            for (auto& t : mesh->tets)
                if (t.is_outside) t.is_removed = true;
        } else {
            if (!params.disable_filtering) {
                emit_progress("filtering outside", 0, 0, true);
                if (params.use_floodfill) {
                    floatTetWild::filter_outside_floodfill(*mesh);
                } else if (params.use_input_for_wn) {
                    floatTetWild::filter_outside(*mesh, points, faces);
                } else {
                    floatTetWild::filter_outside(*mesh);
                }
                if (post_passes > 0)
                    post_optimize();
            }
        }
        stats.kept_max_energy = mesh->get_max_energy();    // removed tets are skipped
        emit_progress("done", 0, 0, true);
    }

    // Improve the kept tets after filtering. fTetWild's main optimization
    // spends its iterations on the whole box, outside tets included; this
    // works on what is left. Filtering only flags tets as removed, so the
    // vertices' conn_tets still list them — drop those first, then freeze the
    // vertices on the boundary of the kept mesh so its surface can't change
    // (is_freezed blocks collapses and smoothing at them, and swaps of edges
    // between two of them). No splits: the size stays as it is.
    void post_optimize() {
        using namespace floatTetWild;
        auto& tets = mesh->tets;
        auto& verts = mesh->tet_vertices;
        for (auto& v : verts) {
            if (v.is_removed)
                continue;
            v.conn_tets.erase(std::remove_if(v.conn_tets.begin(), v.conn_tets.end(),
                                             [&](int t) { return tets[t].is_removed; }),
                              v.conn_tets.end());
        }
        // Boundary faces = faces of exactly one kept tet
        std::vector<std::array<int, 3>> fs;
        fs.reserve(tets.size() * 4);
        for (const auto& t : tets) {
            if (t.is_removed)
                continue;
            for (int j = 0; j < 4; j++) {
                std::array<int, 3> f = {{t[(j + 1) % 4], t[(j + 2) % 4], t[(j + 3) % 4]}};
                std::sort(f.begin(), f.end());
                fs.push_back(f);
            }
        }
        std::sort(fs.begin(), fs.end());
        for (size_t i = 0; i < fs.size();) {
            size_t k = i + 1;
            while (k < fs.size() && fs[k] == fs[i])
                k++;
            if (k - i == 1)
                for (int v : fs[i])
                    verts[v].is_freezed = true;
            i = k;
        }

        for (int i = 0; i < post_passes; i++) {
            double e = mesh->get_max_energy();
            emit_progress("polishing", i, post_passes, true, e, mesh->get_v_num(), mesh->get_t_num());
            if (e < stop_energy)
                break;
            operation(*mesh, *tree, {{0, 1, 1, 1}});
        }
    }

    void getSurfaceIndices(Eigen::MatrixXi &tris, Eigen::MatrixXi &tets, Eigen::MatrixXd &nodes) {
        using namespace floatTetWild;

        std::map<int, int> old2new;
        int cnt_v = 0;
        for (size_t i = 0; i < mesh->tet_vertices.size(); ++i)
            if (!mesh->tet_vertices[i].is_removed)
                old2new[i] = cnt_v++;

        Eigen::MatrixXd V(cnt_v, 3);
        int vi = 0;
        for (size_t i = 0; i < mesh->tet_vertices.size(); ++i)
            if (!mesh->tet_vertices[i].is_removed)
                V.row(vi++) = mesh->tet_vertices[i].pos.cast<double>();

        int cnt_t = 0;
        for (const auto& t : mesh->tets)
            if (!t.is_removed) cnt_t++;

            Eigen::MatrixXi T(cnt_t, 4);
        int ti = 0;
        std::array<int, 4> order = {0, 1, 3, 2};
        for (const auto& t : mesh->tets) {
            if (t.is_removed) continue;
            for (int j = 0; j < 4; ++j)
                T(ti, j) = old2new.at(t[order[j]]);
            ++ti;
        }

        Eigen::MatrixXd Vs;
        Eigen::MatrixXi Ts, I;
        igl::remove_unreferenced(V, T, Vs, Ts, I);

        output_index.assign(mesh->tet_vertices.size(), -1);
        for (const auto& [old_id, new_id] : old2new)
            output_index[old_id] = I(new_id);

        Mesh temp_mesh;
        for (int i = 0; i < Vs.rows(); i++)
            temp_mesh.tet_vertices.emplace_back(Vs.row(i));
        for (int i = 0; i < Ts.rows(); i++)
            temp_mesh.tets.emplace_back(Ts.row(i));

        nodes = Vs;

        tets = Ts;

        ::get_boundary_surface_indices(temp_mesh, tris);
    }

    Eigen::MatrixXi getTaggedFaces(int tag) {
        using namespace floatTetWild;
        std::set<std::array<int, 3>> seen;
        std::vector<std::array<int, 3>> out;
        if (mesh == nullptr || output_index.size() != mesh->tet_vertices.size())
            return Eigen::MatrixXi(0, 3);
        for (const auto& t : mesh->tets) {
            if (t.is_removed)
                continue;
            for (int j = 0; j < 4; j++) {
                if (t.is_surface_fs[j] == NOT_SURFACE || t.is_surface_fs[j] == KNOWN_NOT_SURFACE
                    || t.surface_tags[j] != tag)
                    continue;
                std::array<int, 3> f = {{output_index[t[(j + 1) % 4]],
                                         output_index[t[(j + 2) % 4]],
                                         output_index[t[(j + 3) % 4]]}};
                if (f[0] < 0 || f[1] < 0 || f[2] < 0)
                    continue;
                std::array<int, 3> key = f;
                std::sort(key.begin(), key.end());
                if (seen.insert(key).second)
                    out.push_back(f);
            }
        }
        Eigen::MatrixXi F((Eigen::Index)out.size(), 3);
        for (size_t i = 0; i < out.size(); i++)
            F.row(i) << out[i][0], out[i][1], out[i][2];
        return F;
    }

    void save(const std::string& path) {
        Eigen::MatrixXi F, T;
        Eigen::MatrixXd V;
        getSurfaceIndices(F, T, V);

        floatTetWild::Mesh m;
        for(int i = 0; i < V.rows(); i++)
            m.tet_vertices.emplace_back(V.row(i).cast<Scalar>());
        for(int i = 0; i < T.rows(); i++)
            m.tets.emplace_back(T.row(i));

        auto& params = mesh->params;
        igl::write_triangle_mesh(path + "_" + params.postfix + ".obj", V, F);
        floatTetWild::MeshIO::write_mesh(path + "_" + params.postfix + ".msh", m, false, {}, false);
    }
};

bool FTetWildWrapperImpl::is_initialized = false;

// ====== Delegierende API-Methoden ======
FTetWildWrapper::FTetWildWrapper(double stop_energy, double ideal_edge_length_rel, double eps_rel)
: impl(new FTetWildWrapperImpl(stop_energy, ideal_edge_length_rel, eps_rel)) {}

FTetWildWrapper::~FTetWildWrapper() { delete impl; }

void FTetWildWrapper::loadMeshGeometry(const Eigen::MatrixXd &nodes, const Eigen::MatrixXi &tris,
                                       const Eigen::VectorXi &tags) {
    impl->loadMeshGeometry(nodes, tris, tags);
}

void FTetWildWrapper::tetrahedralize() {
    impl->tetrahedralize();
}

void FTetWildWrapper::save(const std::string &path) {
    impl->save(path);
}

void FTetWildWrapper::getSurfaceIndices(Eigen::MatrixXi &tris, Eigen::MatrixXi &tets, Eigen::MatrixXd &nodes) {
    impl->getSurfaceIndices(tris, tets, nodes);
}

void FTetWildWrapper::setProgressCallback(ProgressCallback cb) {
    impl->progress_cb = std::move(cb);
}

void FTetWildWrapper::requestCancel() {
    impl->cancel_requested.store(true, std::memory_order_release);
}

void FTetWildWrapper::setSizingField(const Eigen::MatrixXd &V, const Eigen::MatrixXi &T,
                                     const Eigen::VectorXd &values) {
    if (V.cols() != 3 || T.cols() != 4 || values.size() != V.rows())
        throw std::invalid_argument("setSizingField: need V (n x 3), T (m x 4), values (n)");
    if (T.size() > 0 && (T.minCoeff() < 0 || T.maxCoeff() >= V.rows()))
        throw std::invalid_argument("setSizingField: tet index out of range");
    // fTetWild wants row-major flattened arrays
    Eigen::Matrix<double, Eigen::Dynamic, 3, Eigen::RowMajor> Vr = V;
    Eigen::Matrix<int, Eigen::Dynamic, 4, Eigen::RowMajor> Tr = T;
    impl->sizing_V = Eigen::Map<const Eigen::VectorXd>(Vr.data(), Vr.size());
    impl->sizing_T = Eigen::Map<const Eigen::VectorXi>(Tr.data(), Tr.size());
    impl->sizing_values = values;
    impl->has_sizing_field = V.rows() > 0 && T.rows() > 0;
}

void FTetWildWrapper::setDisableFiltering(bool disable) {
    impl->disable_filtering = disable;
}

void FTetWildWrapper::setSkipSimplify(bool skip) {
    impl->skip_simplify = skip;
}

void FTetWildWrapper::setMaxIterations(int max_its) {
    impl->max_its = std::max(1, max_its);
}

void FTetWildWrapper::setPostPasses(int passes) {
    impl->post_passes = std::max(0, passes);
}

FTetWildWrapper::RunStats FTetWildWrapper::getRunStats() const {
    return impl->stats;
}

Eigen::MatrixXi FTetWildWrapper::getTaggedFaces(int tag) {
    return impl->getTaggedFaces(tag);
}
